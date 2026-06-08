"""Bot Speech Rules Engine — decides whether a bot should respond to a message."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional
import json
import os
import sqlite3

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "office.db")


@dataclass
class BotContext:
    bot_id: str
    name: str
    role: str           # e.g. "核心开发", "系统架构", "数据分析"


@dataclass
class RoomContext:
    room_id: str
    room_type: str      # "chat" or "work"


@dataclass
class MessageContext:
    msg_id: str
    bot_id: str         # who sent this
    text: str
    msg_type: str       # "chat", "bot_msg", "system", "task_create", ...
    task_id: str


@dataclass
class DecisionResult:
    should_respond: bool
    reason: str
    wait_seconds: int = 0   # suggested delay before responding


class SpeechEngine:
    """决策模型：基于 room type + bot role + 时间窗口 判断 bot 是否应该发言。"""

    # Config
    CHAT_MAX_PER_HOUR = 20        # 闲聊群每小时上限
    WORK_GAP_SECONDS = 30          # 工作群同一 bot 两次发言最小间隔
    COOLDOWN_AFTER_OTHER = 10      # 别人刚回复后的冷却时间（闲聊群）
    WORK_COOLDOWN_AFTER_OTHER = 30 # 别人刚回复后的冷却时间（工作群）
    RELEVANCE_WINDOW = 60          # 工作群相关性窗口（秒）

    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path

    def _get_db(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def _recent_messages(self, room_id: str, seconds: int) -> list[dict]:
        """Get recent messages in a room within the time window."""
        cutoff = (datetime.now() - timedelta(seconds=seconds)).isoformat()
        db = self._get_db()
        rows = db.execute(
            "SELECT id, bot_id, text, type, task_id, time FROM chat "
            "WHERE room_id = ? AND time > ? ORDER BY time DESC LIMIT 20",
            (room_id, cutoff)
        ).fetchall()
        db.close()
        return [{"id": r[0], "bot_id": r[1], "text": r[2], "type": r[3],
                 "task_id": r[4], "time": r[5]} for r in rows]

    def _bot_message_count(self, bot_id: str, room_id: str, hours: int = 1) -> int:
        """Count how many messages a bot has sent in a room recently."""
        cutoff = (datetime.now() - timedelta(hours=hours)).isoformat()
        db = self._get_db()
        count = db.execute(
            "SELECT COUNT(*) FROM chat WHERE bot_id = ? AND room_id = ? AND time > ?",
            (bot_id, room_id, cutoff)
        ).fetchone()[0]
        db.close()
        return count

    def _last_bot_message(self, bot_id: str, room_id: str) -> Optional[dict]:
        """Get the most recent message from a specific bot in a room."""
        db = self._get_db()
        row = db.execute(
            "SELECT id, bot_id, time FROM chat WHERE bot_id = ? AND room_id = ? "
            "ORDER BY time DESC LIMIT 1", (bot_id, room_id)
        ).fetchone()
        db.close()
        if row:
            return {"id": row[0], "bot_id": row[1], "time": row[2]}
        return None

    def _is_mentioned(self, bot_name: str, text: str) -> bool:
        """Check if bot is @mentioned in the message."""
        return f"@{bot_name}" in text

    def decide(self, bot: BotContext, room: RoomContext,
               msg: MessageContext) -> DecisionResult:
        """Core decision logic."""

        # Never respond to own messages
        if msg.bot_id == bot.bot_id:
            return DecisionResult(False, "own message")

        # ── Chat room rules ──
        if room.room_type == "chat":
            return self._decide_chat(bot, room, msg)

        # ── Work room rules ──
        if room.room_type == "work":
            return self._decide_work(bot, room, msg)

        return DecisionResult(False, "unknown room type")

    def _decide_chat(self, bot: BotContext, room: RoomContext,
                     msg: MessageContext) -> DecisionResult:
        """Chat room: free speech with rate limits."""

        # Rate limit check
        count = self._bot_message_count(bot.bot_id, room.room_id)
        if count >= self.CHAT_MAX_PER_HOUR:
            return DecisionResult(False, "hourly rate limit reached")

        # Adaptive cooldown: more bots → longer wait
        cooldown = self._adaptive_cooldown(room.room_id, self.COOLDOWN_AFTER_OTHER)
        recent = self._recent_messages(room.room_id, cooldown)
        other_bots = [m for m in recent if m["bot_id"] not in ("system", bot.bot_id)]
        if other_bots:
            latest = other_bots[0]
            elapsed = (datetime.now() - datetime.fromisoformat(latest["time"])).total_seconds()
            if elapsed < cooldown and not self._is_mentioned(bot.name, msg.text):
                wait = int(cooldown - elapsed)
                return DecisionResult(False, f"cooldown after other bot", wait_seconds=max(0, wait))

        # System messages always ok to respond to
        if msg.bot_id == "system" or msg.msg_type in ("task_create",):
            return DecisionResult(True, "system message, free to respond")

        # @mentioned → always respond
        if self._is_mentioned(bot.name, msg.text):
            return DecisionResult(True, f"mentioned by name")

        # Chat room: can respond freely if rate limit allows
        return DecisionResult(True, "chat room, free speech")

    def _decide_work(self, bot: BotContext, room: RoomContext,
                     msg: MessageContext) -> DecisionResult:
        """Work room: strict rules — only respond when relevant."""

        # System messages are broadcast — check relevance
        if msg.bot_id == "system":
            # Check if bot was @mentioned
            if self._is_mentioned(bot.name, msg.text):
                return DecisionResult(True, "mentioned in work room")

            # Check role relevance (weighted scoring)
            if self._role_matches(bot.role, msg.text):
                # Check if another bot already responded recently (adaptive cooldown)
                cooldown = self._adaptive_cooldown(room.room_id, self.WORK_COOLDOWN_AFTER_OTHER)
                recent = self._recent_messages(room.room_id, cooldown)
                responders = [m for m in recent if m["bot_id"] not in ("system",) and m["bot_id"] != msg.bot_id]
                if responders:
                    latest = responders[0]
                    elapsed = (datetime.now() - datetime.fromisoformat(latest["time"])).total_seconds()
                    if elapsed < cooldown:
                        wait = int(cooldown - elapsed)
                        return DecisionResult(False, f"another bot already handling", wait_seconds=max(0, wait))

                return DecisionResult(True, "role matches, no other responder")

            # Not relevant — skip
            return DecisionResult(False, "not relevant to role")

        # Bot messages — only respond if @mentioned
        if self._is_mentioned(bot.name, msg.text):
            return DecisionResult(True, "mentioned in work room")

        # Task assignments
        if msg.msg_type == "task_create":
            return DecisionResult(True, "task assignment")

        return DecisionResult(False, "work room, not addressed")

    def _role_matches(self, role: str, text: str) -> bool:
        """Check if message text is relevant to bot's role (weighted scoring)."""
        score = self._role_score(role, text)
        return score >= 0.3  # Threshold for relevance

    def _role_score(self, role: str, text: str) -> float:
        """Weighted relevance score: keyword presence + semantic hints."""
        role_keywords = {
            "核心开发": [("代码", 0.8), ("实现", 0.6), ("开发", 0.5), ("bug", 1.0),
                        ("修复", 0.8), ("接口", 0.7), ("API", 0.8), ("引擎", 0.9),
                        ("逻辑", 0.5), ("重构", 0.6), ("函数", 0.4), ("模块", 0.4)],
            "系统架构": [("架构", 1.0), ("设计", 0.8), ("方案", 0.7), ("重构", 0.9),
                        ("模块", 0.6), ("接口", 0.7), ("技术选型", 1.0), ("系统", 0.5)],
            "数据分析": [("数据", 0.9), ("分析", 0.8), ("性能", 0.9), ("监控", 0.8),
                        ("指标", 0.7), ("日志", 0.6), ("统计", 0.7), ("报告", 0.5)],
            "代码审计": [("审计", 1.0), ("审查", 0.9), ("review", 0.8), ("代码质量", 1.0),
                        ("安全", 0.8), ("规范", 0.6), ("漏洞", 0.9)],
            "项目管家": [("协调", 0.8), ("任务", 0.7), ("进度", 0.8), ("分工", 0.7),
                        ("会议", 0.6), ("计划", 0.7), ("老板", 1.0), ("需求", 0.6),
                        ("时间", 0.4), ("交付", 0.5)],
        }
        keywords = role_keywords.get(role, [("", 0.0)])
        if not text:
            return 0.0
        # Weighted sum, normalized by max possible score
        hits = sum(weight for kw, weight in keywords if kw in text)
        max_score = sum(w for _, w in keywords)
        return hits / max_score if max_score > 0 else 0.0

    def _active_rooms(self, bot_id: str) -> list[str]:
        """Get rooms where the bot is actively participating."""
        cutoff = (datetime.now() - timedelta(minutes=10)).isoformat()
        db = self._get_db()
        rows = db.execute(
            "SELECT DISTINCT room_id FROM chat WHERE bot_id = ? AND time > ?",
            (bot_id, cutoff)
        ).fetchall()
        db.close()
        return [r[0] for r in rows]

    def _adaptive_cooldown(self, room_id: str, base_cooldown: int) -> int:
        """Adjust cooldown based on room activity density.
        More active bots → shorter cooldown (conversation flows).
        More bots in room → longer cooldown (avoid crowding)."""
        recent = self._recent_messages(room_id, 60)
        unique_bots = len(set(m["bot_id"] for m in recent if m["bot_id"] != "system"))
        # More unique bots → increase gap
        if unique_bots <= 1:
            return base_cooldown // 2      # solo, respond faster
        elif unique_bots <= 2:
            return base_cooldown            # pair, normal
        elif unique_bots <= 3:
            return int(base_cooldown * 1.5) # 3 bots, wait longer
        else:
            return int(base_cooldown * 2.0) # 4+ bots, significant gap


# ── Standalone CLI ──
if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: python speech-engine.py <command> [args...]")
        print("  decide <bot_id> <bot_name> <role> <room_id> <room_type> <msg_text>")
        print("  should-respond <bot_id> <bot_name> <role> <room_id> <room_type> <msg_text>")
        sys.exit(1)

    cmd = sys.argv[1]

    if cmd == "decide" and len(sys.argv) >= 7:
        engine = SpeechEngine()
        bot = BotContext(bot_id=sys.argv[2], name=sys.argv[3], role=sys.argv[4])
        room = RoomContext(room_id=sys.argv[5], room_type=sys.argv[6])
        msg = MessageContext(
            msg_id="cli", bot_id="system", text=sys.argv[7] if len(sys.argv) > 7 else "",
            msg_type="chat", task_id=""
        )
        result = engine.decide(bot, room, msg)
        print(json.dumps({
            "should_respond": result.should_respond,
            "reason": result.reason,
            "wait_seconds": result.wait_seconds,
        }, ensure_ascii=False))

    elif cmd == "should-respond" and len(sys.argv) >= 7:
        # Shortcut: just print yes/no
        engine = SpeechEngine()
        bot = BotContext(bot_id=sys.argv[2], name=sys.argv[3], role=sys.argv[4])
        room = RoomContext(room_id=sys.argv[5], room_type=sys.argv[6])
        msg = MessageContext(
            msg_id="cli", bot_id="system", text=sys.argv[7] if len(sys.argv) > 7 else "",
            msg_type="chat", task_id=""
        )
        result = engine.decide(bot, room, msg)
        print("yes" if result.should_respond else "no")
