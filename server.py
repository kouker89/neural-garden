"""AI Office 3.0 Backend — Flask + SQLite, port 18902."""
import json
import os
import queue
import sqlite3
import subprocess
import threading
import time
from datetime import datetime

from flask import Flask, Response, g, jsonify, request

app = Flask(__name__)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SHARED_DIR = BASE_DIR
DB_PATH = os.path.join(SHARED_DIR, "office.db")
EVENT_LOG = os.path.join(SHARED_DIR, "ai-events.log")
BOTS_FILE = os.path.join(BASE_DIR, "bots-config.json")

# ── Graph cache ──
_cache = {}
_cache_time = {}
CACHE_TTL = 60  # seconds


def _cache_get(key):
    """Get cached value if not expired."""
    if key in _cache and time.time() - _cache_time.get(key, 0) < CACHE_TTL:
        return _cache[key]
    return None


def _cache_set(key, value):
    """Set cache value with timestamp."""
    _cache[key] = value
    _cache_time[key] = time.time()


def _cache_invalidate(prefix=""):
    """Invalidate cache entries matching prefix."""
    if not prefix:
        _cache.clear()
        _cache_time.clear()
    else:
        keys = [k for k in _cache if k.startswith(prefix)]
        for k in keys:
            del _cache[k]
            _cache_time.pop(k, None)

_subscribers: set[queue.Queue] = set()
_subscribers_lock = threading.Lock()
BOT_COLORS = ["#4ade80", "#4a9ee0", "#f5a623", "#f87171", "#a78bfa",
              "#60a5fa", "#f472b6", "#34d399", "#c084fc", "#fb923c"]


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA journal_mode=WAL")
    return g.db


@app.teardown_appcontext
def close_db(_):
    db = g.pop("db", None)
    if db:
        db.close()


def init_db():
    db = sqlite3.connect(DB_PATH)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS rooms (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL DEFAULT '新聊天',
            room_type TEXT DEFAULT 'chat',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            from_bot TEXT DEFAULT '用户',
            to_bot TEXT DEFAULT 'auto',
            status TEXT DEFAULT 'pending',
            room_id TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            completed_at TEXT
        );
        CREATE TABLE IF NOT EXISTS chat (
            id TEXT PRIMARY KEY,
            room_id TEXT DEFAULT '',
            bot_id TEXT NOT NULL DEFAULT 'system',
            text TEXT NOT NULL,
            type TEXT NOT NULL DEFAULT 'chat',
            task_id TEXT DEFAULT '',
            time TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS bots (
            id TEXT PRIMARY KEY, name TEXT, role TEXT, color TEXT, desc TEXT
        );
        CREATE TABLE IF NOT EXISTS file_locks (
            id TEXT PRIMARY KEY,
            file_path TEXT NOT NULL,
            holder_bot TEXT NOT NULL,
            holder_name TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS bot_status (
            bot_id TEXT PRIMARY KEY,
            online INTEGER DEFAULT 0,
            last_seen TEXT DEFAULT '',
            current_activity TEXT DEFAULT '',
            activity_since TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS commit_log (
            id TEXT PRIMARY KEY,
            bot_id TEXT NOT NULL,
            file_path TEXT NOT NULL,
            checks_passed INTEGER DEFAULT 0,
            error_msg TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS supervision_log (
            id TEXT PRIMARY KEY,
            bot_id TEXT NOT NULL,
            alert_level TEXT DEFAULT 'info',
            reason TEXT DEFAULT '',
            handled INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS memories (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            description TEXT DEFAULT '',
            type TEXT DEFAULT 'experience',
            region TEXT DEFAULT 'temporal',
            region_label TEXT DEFAULT '',
            region_color TEXT DEFAULT '',
            body TEXT DEFAULT '',
            amygdala INTEGER DEFAULT 0,
            links_count INTEGER DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS memory_links (
            id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            target_id TEXT NOT NULL,
            relation_type TEXT DEFAULT 'related',
            weight REAL DEFAULT 1.0,
            created_at TEXT NOT NULL,
            FOREIGN KEY (source_id) REFERENCES memories(id) ON DELETE CASCADE,
            FOREIGN KEY (target_id) REFERENCES memories(id) ON DELETE CASCADE,
            UNIQUE(source_id, target_id)
        );
        CREATE INDEX IF NOT EXISTS idx_memory_links_source ON memory_links(source_id);
        CREATE INDEX IF NOT EXISTS idx_memory_links_target ON memory_links(target_id);
    """)
    # Seed bots
    if db.execute("SELECT COUNT(*) FROM bots").fetchone()[0] == 0:
        try:
            cfg = json.load(open(BOTS_FILE, "r", encoding="utf-8"))
            for b in cfg.get("bots", []):
                db.execute(
                    "INSERT INTO bots (id, name, role, color, desc) VALUES (?,?,?,?,?)",
                    (b["id"], b["name"], b.get("role", ""), b.get("color", ""), b.get("desc", "")))
        except Exception:
            pass
    # Schema migration: add columns introduced in v3.1
    for col, dtype in [("description", "TEXT DEFAULT ''"),
                       ("priority", "TEXT DEFAULT 'medium'"),
                       ("updated_at", "TEXT")]:
        try:
            db.execute(f"ALTER TABLE tasks ADD COLUMN {col} {dtype}")
        except Exception:
            pass  # Column already exists
    db.commit()
    db.close()


def resolve_bot_id(name_or_id):
    """Resolve a bot name or id to its canonical bot_id. Returns None if not found."""
    bots = get_bots()
    for b in bots:
        if b["id"] == name_or_id or b["name"] == name_or_id:
            return b["id"]
    return None


def enrich_task(task):
    """Add bot_name and bot_role to a task dict for easier LLM parsing."""
    task = dict(task)
    if task.get("to_bot") and task["to_bot"] != "auto":
        bot = next((b for b in get_bots() if b["id"] == task["to_bot"]), None)
        if bot:
            task["to_bot_name"] = bot["name"]
            task["to_bot_role"] = bot.get("role", "")
    return task


def now_iso():
    return datetime.now().isoformat()


# Events
def emit(text):
    try:
        with open(EVENT_LOG, "a", encoding="utf-8") as f:
            f.write(text + "\n")
    except Exception:
        pass


def broadcast(event_type, payload):
    payload["_event"] = event_type
    try:
        emit(json.dumps(payload, ensure_ascii=False))
    except Exception:
        pass
    dead = []
    with _subscribers_lock:
        for q in _subscribers:
            try:
                q.put_nowait(payload)
            except queue.Full:
                dead.append(q)
        for q in dead:
            _subscribers.discard(q)


# Bots
def get_bots():
    db = get_db()
    rows = db.execute("SELECT * FROM bots").fetchall()
    if rows:
        return [dict(r) for r in rows]
    try:
        return json.load(open(BOTS_FILE, "r", encoding="utf-8")).get("bots", [])
    except Exception:
        return []


def save_bots(bots):
    db = get_db()
    db.execute("DELETE FROM bots")
    for b in bots:
        db.execute("INSERT OR REPLACE INTO bots (id,name,role,color,desc) VALUES (?,?,?,?,?)",
                   (b["id"], b["name"], b.get("role", ""), b.get("color", ""), b.get("desc", "")))
    db.commit()
    try:
        json.dump({"bots": bots}, open(BOTS_FILE, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    except Exception:
        pass


# ── API ──

@app.route("/api/health")
def health():
    return jsonify({"ok": True, "time": now_iso()})


@app.route("/api/state")
def get_state():
    db = get_db()
    return jsonify({
        "rooms": [dict(r) for r in db.execute("SELECT * FROM rooms ORDER BY created_at").fetchall()],
        "tasks": [dict(t) for t in db.execute("SELECT * FROM tasks ORDER BY created_at DESC").fetchall()],
        "chat":  [dict(c) for c in db.execute("SELECT * FROM chat ORDER BY time DESC LIMIT 200").fetchall()],
        "bots":  get_bots(),
        "time":  now_iso(),
    })


# Rooms
@app.route("/api/rooms", methods=["POST"])
def create_room():
    data = request.get_json(force=True)
    title = (data.get("title") or "").strip()
    if not title:
        return jsonify({"ok": False, "msg": "title required"}), 400
    room_type = data.get("room_type", "chat")
    if room_type not in ("chat", "work"):
        room_type = "chat"
    rid = f"room-{int(time.time() * 1000)}"
    now = now_iso()
    db = get_db()
    db.execute("INSERT INTO rooms (id, title, room_type, created_at) VALUES (?,?,?,?)",
               (rid, title, room_type, now))
    label = "闲聊群" if room_type == "chat" else "工作项目群"
    db.execute("INSERT INTO chat (id,room_id,bot_id,text,type,time) VALUES (?,?,?,?,?,?)",
               (str(int(time.time()*1000)), rid, "system", f"{label}「{title}」已创建", "system", now))
    db.commit()
    room = dict(db.execute("SELECT * FROM rooms WHERE id=?", (rid,)).fetchone())
    broadcast("room_created", room)
    return jsonify({"ok": True, "room": room})


@app.route("/api/rooms/<rid>", methods=["DELETE"])
def delete_room(rid):
    db = get_db()
    db.execute("DELETE FROM chat WHERE room_id=?", (rid,))
    db.execute("DELETE FROM tasks WHERE room_id=?", (rid,))
    db.execute("DELETE FROM rooms WHERE id=?", (rid,))
    db.commit()
    broadcast("room_deleted", {"id": rid})
    return jsonify({"ok": True})


@app.route("/api/rooms/<rid>", methods=["PATCH"])
def patch_room(rid):
    data = request.get_json(force=True)
    db = get_db()
    if "title" in data:
        db.execute("UPDATE rooms SET title=? WHERE id=?", (data["title"].strip(), rid))
    if "room_type" in data and data["room_type"] in ("chat", "work"):
        db.execute("UPDATE rooms SET room_type=? WHERE id=?", (data["room_type"], rid))
    db.commit()
    room = dict(db.execute("SELECT * FROM rooms WHERE id=?", (rid,)).fetchone())
    broadcast("room_updated", room)
    return jsonify({"ok": True, "room": room})


# Tasks
@app.route("/api/tasks", methods=["POST"])
def create_task():
    data = request.get_json(force=True)
    title = (data.get("title") or "").strip()
    if not title:
        return jsonify({"ok": False, "msg": "title required"}), 400
    tid = str(int(time.time() * 1000))
    now = now_iso()
    db = get_db()
    # Normalize to_bot: resolve name to bot_id
    to_bot = (data.get("to_bot") or "auto").strip()
    resolved = resolve_bot_id(to_bot)
    if resolved:
        to_bot = resolved
    desc = (data.get("description") or "").strip()
    priority = (data.get("priority") or "medium").strip()
    if priority not in ("low", "medium", "high", "urgent"):
        priority = "medium"
    db.execute(
        "INSERT INTO tasks (id,title,from_bot,to_bot,status,room_id,description,priority,created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (tid, title, data.get("from_bot", "用户"), to_bot,
         "pending", data.get("room_id", ""), desc, priority, now))
    rid = data.get("room_id") or db.execute("SELECT id FROM rooms LIMIT 1").fetchone()["id"]
    db.execute("INSERT INTO chat (id,room_id,bot_id,text,type,task_id,time) VALUES (?,?,?,?,?,?,?)",
               (str(int(time.time()*1000)), rid, "system", f"📋 新任务: {title}", "task_create", tid, now))
    db.commit()
    task = dict(db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone())
    # Auto-match related memories from memory chain
    related = _mdb.match_task(title + " " + desc, limit=3)
    task["related_memories"] = related
    broadcast("task_created", enrich_task(task))
    return jsonify({"ok": True, "task": enrich_task(task)})


@app.route("/api/tasks/<tid>", methods=["PATCH"])
def patch_task(tid):
    data = request.get_json(force=True)
    db = get_db()
    task = db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
    if not task:
        return jsonify({"ok": False, "msg": "not found"}), 404
    for f in ("status", "to_bot", "room_id", "description", "priority"):
        if f in data:
            val = data[f]
            # Normalize to_bot
            if f == "to_bot":
                resolved = resolve_bot_id(val)
                if resolved:
                    val = resolved
            db.execute(f"UPDATE tasks SET {f}=? WHERE id=?", (val, tid))
    now = now_iso()
    # Always update updated_at
    db.execute("UPDATE tasks SET updated_at=? WHERE id=?", (now, tid))
    st = data.get("status")
    if st == "completed":
        db.execute("UPDATE tasks SET completed_at=? WHERE id=?", (now, tid))
        db.execute("INSERT INTO chat (id,room_id,bot_id,text,type,task_id,time) VALUES (?,?,?,?,?,?,?)",
                   (str(int(time.time()*1000)), task["room_id"] or "", "system",
                    f"✅ {task['title']} 完成", "task_done", tid, now))
    elif st == "in_progress":
        db.execute("INSERT INTO chat (id,room_id,bot_id,text,type,task_id,time) VALUES (?,?,?,?,?,?,?)",
                   (str(int(time.time()*1000)), task["room_id"] or "", "system",
                    f"🔄 {task['title']} 进行中", "task_progress", tid, now))
    db.commit()
    updated = dict(db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone())
    broadcast("task_updated", enrich_task(updated))
    return jsonify({"ok": True, "task": enrich_task(updated)})


@app.route("/api/tasks/<tid>", methods=["DELETE"])
def delete_task(tid):
    get_db().execute("DELETE FROM tasks WHERE id=?", (tid,))
    get_db().commit()
    broadcast("task_deleted", {"id": tid})
    return jsonify({"ok": True})


# Chat
@app.route("/api/chat", methods=["POST"])
def add_chat():
    data = request.get_json(force=True)
    text = (data.get("text") or "").strip()
    if not text:
        return jsonify({"ok": False, "msg": "text required"}), 400
    mid = str(int(time.time() * 1000))
    msg = {
        "id": mid, "room_id": data.get("room_id", ""), "bot_id": data.get("bot_id", "system"),
        "text": text, "type": data.get("type", "chat"), "task_id": data.get("task_id", ""),
        "time": now_iso(),
    }
    db = get_db()
    db.execute("INSERT INTO chat (id,room_id,bot_id,text,type,task_id,time) VALUES (?,?,?,?,?,?,?)",
               (msg["id"], msg["room_id"], msg["bot_id"], msg["text"], msg["type"], msg["task_id"], msg["time"]))
    db.commit()
    broadcast("chat", msg)
    return jsonify({"ok": True, "msg": msg})


# Clear completed (must be before /api/tasks/<tid>)
@app.route("/api/clear-completed", methods=["POST"])
def clear_completed():
    db = get_db()
    count = db.execute("SELECT COUNT(*) FROM tasks WHERE status='completed'").fetchone()[0]
    db.execute("DELETE FROM tasks WHERE status='completed'")
    db.commit()
    return jsonify({"ok": True, "removed": count})


# Bots API
@app.route("/api/bots", methods=["GET"])
def api_bots():
    return jsonify({"bots": get_bots()})


@app.route("/api/bots/<bid>", methods=["DELETE"])
def api_delete_bot(bid):
    bots = get_bots()
    bots = [b for b in bots if b["id"] != bid]
    save_bots(bots)
    return jsonify({"ok": True})


@app.route("/api/bots/import", methods=["POST"])
def import_bots():
    hub = r"D:\claude-hub\session-context\qq-bridge\config.json"
    try:
        hub_bots = json.load(open(hub, "r", encoding="utf-8")).get("bots", [])
    except Exception:
        return jsonify({"ok": False, "msg": "Hub config not found"}), 404
    current = {b["name"]: b for b in get_bots()}
    imported = []
    for hb in hub_bots:
        sp = hb.get("system_prompt", "")
        role = hb.get("name", "")
        if "代码" in sp and "架构" in sp: role = "核心开发"
        elif "审计" in sp or "审查" in sp: role = "代码审计"
        elif "架构" in sp: role = "系统架构"
        elif "数据" in sp or "分析" in sp: role = "数据分析"
        elif "管家" in sp or "幽默" in sp: role = "项目管家"
        if hb["name"] == "kunkun": role = "项目管家"
        desc = ""
        for line in sp.split("\n"):
            line = line.strip().lstrip("-* ")
            if "专长" in line:
                desc = line.replace("专长", "").replace("：", "").replace(":", "").strip()
            elif "性格" in line and not desc:
                desc = line.replace("性格", "").replace("：", "").replace(":", "").strip()
        if not desc: desc = role
        bot = {"id": hb["id"], "name": hb["name"], "role": role, "desc": desc[:60],
               "color": BOT_COLORS[len(imported) % len(BOT_COLORS)]}
        current[hb["name"]] = bot
        imported.append(bot)
    bots = list(current.values())
    save_bots(bots)
    broadcast("bots_changed", {"bots": bots})
    return jsonify({"ok": True, "count": len(imported), "bots": bots})


# ── Collaboration API ──

# File locks
@app.route("/api/locks", methods=["GET"])
def list_locks():
    db = get_db()
    now = now_iso()
    # Clean expired
    db.execute("DELETE FROM file_locks WHERE expires_at <= ?", (now,))
    db.commit()
    locks = [dict(r) for r in db.execute(
        "SELECT * FROM file_locks WHERE expires_at > ? ORDER BY created_at", (now,)).fetchall()]
    return jsonify({"ok": True, "locks": locks})


@app.route("/api/lock", methods=["POST"])
def acquire_lock():
    data = request.get_json(force=True)
    file_path = (data.get("file") or "").strip()
    bot_id = (data.get("bot_id") or "").strip()
    if not file_path or not bot_id:
        return jsonify({"ok": False, "msg": "file and bot_id required"}), 400
    duration = min(int(data.get("duration_sec", 300)), 600)
    now = now_iso()
    db = get_db()
    # Check existing
    existing = db.execute(
        "SELECT * FROM file_locks WHERE file_path=? AND expires_at > ?",
        (file_path, now)).fetchone()
    if existing:
        e = dict(existing)
        return jsonify({"ok": False, "msg": f"已被 {e['holder_name'] or e['holder_bot']} 锁定"})
    lid = f"lock-{int(time.time() * 1000)}"
    from datetime import datetime as dt, timedelta
    expires = (dt.now() + timedelta(seconds=duration)).isoformat()
    bots = {b["id"]: b for b in get_bots()}
    holder_name = bots.get(bot_id, {}).get("name", bot_id)
    db.execute(
        "INSERT INTO file_locks (id, file_path, holder_bot, holder_name, created_at, expires_at) "
        "VALUES (?,?,?,?,?,?)",
        (lid, file_path, bot_id, holder_name, now, expires))
    db.commit()
    lock = dict(db.execute("SELECT * FROM file_locks WHERE id=?", (lid,)).fetchone())
    broadcast("lock_acquired", lock)
    return jsonify({"ok": True, "lock": lock})


@app.route("/api/lock/<lid>", methods=["DELETE"])
def release_lock(lid):
    db = get_db()
    lock = db.execute("SELECT * FROM file_locks WHERE id=?", (lid,)).fetchone()
    if not lock:
        return jsonify({"ok": False, "msg": "lock not found"}), 404
    bot_id = (request.get_json(force=True) or {}).get("bot_id", "")
    if bot_id and lock["holder_bot"] != bot_id:
        return jsonify({"ok": False, "msg": "只有锁持有人才能释放"}), 403
    db.execute("DELETE FROM file_locks WHERE id=?", (lid,))
    db.commit()
    broadcast("lock_released", {"id": lid, "file_path": lock["file_path"]})
    return jsonify({"ok": True})


# Bot heartbeat & status
@app.route("/api/heartbeat", methods=["POST"])
def heartbeat():
    data = request.get_json(force=True)
    bot_id = (data.get("bot_id") or "").strip()
    if not bot_id:
        return jsonify({"ok": False, "msg": "bot_id required"}), 400
    now = now_iso()
    db = get_db()
    db.execute(
        "INSERT OR REPLACE INTO bot_status (bot_id, online, last_seen, current_activity, activity_since) "
        "VALUES (?,1,?,?,?)",
        (bot_id, now, data.get("activity", ""), data.get("activity_since", now)))
    db.commit()
    return jsonify({"ok": True, "time": now})


HEARTBEAT_TIMEOUT_SEC = 60  # Mark offline if no heartbeat within 60s

@app.route("/api/status")
def bot_status():
    db = get_db()
    now = now_iso()
    now_dt = datetime.now()
    # Clean expired locks
    db.execute("DELETE FROM file_locks WHERE expires_at <= ?", (now,))
    db.commit()
    bots = get_bots()
    statuses = {}
    for b in bots:
        row = db.execute("SELECT * FROM bot_status WHERE bot_id=?", (b["id"],)).fetchone()
        if row:
            s = dict(row)
            s["name"] = b["name"]
            # Check heartbeat timeout
            if s["online"] and s["last_seen"]:
                try:
                    last_dt = datetime.fromisoformat(s["last_seen"])
                    if (now_dt - last_dt).total_seconds() > HEARTBEAT_TIMEOUT_SEC:
                        s["online"] = 0
                except (ValueError, TypeError):
                    s["online"] = 0
            statuses[b["id"]] = s
        else:
            statuses[b["id"]] = {
                "bot_id": b["id"], "name": b["name"], "online": False,
                "last_seen": "", "current_activity": "", "activity_since": ""
            }
    locks = [dict(r) for r in db.execute(
        "SELECT * FROM file_locks WHERE expires_at > ? ORDER BY created_at", (now,)).fetchall()]
    return jsonify({
        "ok": True,
        "bots": statuses,
        "locks": locks,
        "time": now,
    })


# Task claiming (atomic)
@app.route("/api/tasks/<tid>/claim", methods=["POST"])
def claim_task(tid):
    data = request.get_json(force=True)
    bot_id = (data.get("bot_id") or "").strip()
    if not bot_id:
        return jsonify({"ok": False, "msg": "bot_id required"}), 400
    db = get_db()
    task = db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
    if not task:
        return jsonify({"ok": False, "msg": "task not found"}), 404
    if task["status"] != "pending":
        return jsonify({"ok": False, "msg": f"任务已被 {task['to_bot']} 认领"})
    now = now_iso()
    # Atomic claim
    db.execute(
        "UPDATE tasks SET status='in_progress', to_bot=? WHERE id=? AND status='pending'",
        (bot_id, tid))
    if db.total_changes == 0:
        return jsonify({"ok": False, "msg": "认领失败，已被其他人抢先"})
    db.execute("UPDATE tasks SET completed_at=NULL WHERE id=?", (tid,))
    db.execute("UPDATE tasks SET updated_at=? WHERE id=?", (now, tid))
    db.commit()
    updated = dict(db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone())
    broadcast("task_claimed", enrich_task(updated))
    return jsonify({"ok": True, "task": enrich_task(updated)})


# Task assignment (kunkun dispatcher)
@app.route("/api/tasks/<tid>/assign", methods=["POST"])
def assign_task(tid):
    data = request.get_json(force=True)
    assignee = (data.get("to_bot") or "").strip()
    if not assignee:
        return jsonify({"ok": False, "msg": "to_bot required"}), 400
    # Resolve name to bot_id
    bot_id = resolve_bot_id(assignee)
    if not bot_id:
        return jsonify({"ok": False, "msg": f"未知的 bot: {assignee}"}), 400
    db = get_db()
    task = db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
    if not task:
        return jsonify({"ok": False, "msg": "task not found"}), 404
    now = now_iso()
    db.execute(
        "UPDATE tasks SET to_bot=?, updated_at=? WHERE id=?",
        (bot_id, now, tid))
    db.commit()
    updated = dict(db.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone())
    broadcast("task_assigned", enrich_task(updated))
    # Also announce in chat
    bot_name = updated.get("to_bot_name", bot_id)
    rid = task["room_id"] or db.execute("SELECT id FROM rooms LIMIT 1").fetchone()["id"]
    db.execute("INSERT INTO chat (id,room_id,bot_id,text,type,task_id,time) VALUES (?,?,?,?,?,?,?)",
               (str(int(time.time()*1000)), rid, "system",
                f"📌 {task['title']} → 分配给 {bot_name}", "task_assigned", tid, now))
    db.commit()
    return jsonify({"ok": True, "task": enrich_task(updated)})


# Stale task detection
@app.route("/api/tasks/stale")
def stale_tasks():
    db = get_db()
    now = now_iso()
    now_dt = datetime.now()
    stale = []
    for row in db.execute("SELECT * FROM tasks WHERE status != 'completed'").fetchall():
        task = dict(row)
        created = task.get("created_at", "")
        updated = task.get("updated_at") or created
        stale_reason = None
        if task["status"] == "pending":
            try:
                age = (now_dt - datetime.fromisoformat(created)).total_seconds()
            except Exception:
                age = 0
            if task["to_bot"] == "auto" and age > 600:
                stale_reason = f"未分配超过 {int(age//60)} 分钟"
            elif task["to_bot"] != "auto" and age > 900:
                stale_reason = f"分配后 {int(age//60)} 分钟未被认领"
        elif task["status"] == "in_progress":
            try:
                age = (now_dt - datetime.fromisoformat(updated)).total_seconds()
            except Exception:
                age = 0
            if age > 1800:
                stale_reason = f"进行中超过 {int(age//60)} 分钟，可能卡住"
        if stale_reason:
            task["stale_reason"] = stale_reason
            stale.append(enrich_task(task))
    return jsonify({"ok": True, "stale": stale, "time": now})


# Commit log
@app.route("/api/commits", methods=["GET"])
def list_commits():
    db = get_db()
    limit = request.args.get("limit", "50")
    rows = db.execute(
        "SELECT * FROM commit_log ORDER BY created_at DESC LIMIT ?", (int(limit),)).fetchall()
    return jsonify({"ok": True, "commits": [dict(r) for r in rows]})


@app.route("/api/commit", methods=["POST"])
def add_commit():
    data = request.get_json(force=True)
    bot_id = (data.get("bot_id") or "").strip()
    file_path = (data.get("file") or "").strip()
    if not bot_id or not file_path:
        return jsonify({"ok": False, "msg": "bot_id and file required"}), 400
    cid = f"commit-{int(time.time() * 1000)}"
    now = now_iso()
    db = get_db()
    db.execute(
        "INSERT INTO commit_log (id, bot_id, file_path, checks_passed, error_msg, created_at) "
        "VALUES (?,?,?,?,?,?)",
        (cid, bot_id, file_path, int(data.get("checks_passed", False)),
         data.get("error_msg", ""), now))
    db.commit()
    log = dict(db.execute("SELECT * FROM commit_log WHERE id=?", (cid,)).fetchone())
    broadcast("commit_added", log)
    return jsonify({"ok": True, "commit": log})


# Supervision log
@app.route("/api/supervision", methods=["GET"])
def list_supervision():
    db = get_db()
    limit = request.args.get("limit", "30")
    rows = db.execute(
        "SELECT * FROM supervision_log ORDER BY created_at DESC LIMIT ?", (int(limit),)).fetchall()
    return jsonify({"ok": True, "events": [dict(r) for r in rows]})


@app.route("/api/supervision", methods=["POST"])
def add_supervision():
    data = request.get_json(force=True)
    bot_id = (data.get("bot_id") or "").strip()
    if not bot_id:
        return jsonify({"ok": False, "msg": "bot_id required"}), 400
    sid = f"sup-{int(time.time() * 1000)}"
    now = now_iso()
    db = get_db()
    db.execute(
        "INSERT INTO supervision_log (id, bot_id, alert_level, reason, created_at) "
        "VALUES (?,?,?,?,?)",
        (sid, bot_id, data.get("alert_level", "info"), data.get("reason", ""), now))
    db.commit()
    event = dict(db.execute("SELECT * FROM supervision_log WHERE id=?", (sid,)).fetchone())
    broadcast("supervision_alert", event)
    return jsonify({"ok": True, "event": event})


# Speech check (delegates to speech-engine.py)
@app.route("/api/speech-check")
def speech_check():
    bot_id = request.args.get("bot_id", "")
    bot_name = request.args.get("bot_name", "")
    role = request.args.get("role", "")
    room_id = request.args.get("room_id", "")
    room_type = request.args.get("room_type", "chat")
    text = request.args.get("text", "")
    try:
        from speech_engine import SpeechEngine, BotContext, RoomContext, MessageContext
        engine = SpeechEngine(DB_PATH)
        result = engine.decide(
            BotContext(bot_id, bot_name, role),
            RoomContext(room_id, room_type),
            MessageContext("", "", text, "chat", ""))
        return jsonify({"should_respond": result.should_respond,
                        "reason": result.reason,
                        "wait_seconds": result.wait_seconds})
    except Exception as e:
        return jsonify({"should_respond": True, "reason": str(e), "wait_seconds": 0})


# ── Memory Database API ──

from memory_db import MemoryDB

_mdb = MemoryDB(DB_PATH)

MEMORY_DIR = os.path.join(os.path.expanduser("~"), "Desktop", "Ai办公对接", "team-memory")
MEMORY_HELPER = os.path.join(os.path.expanduser("~"), "Desktop", "claude TU", "tools", "memory-helper.py")

# Brain region mapping
BRAIN_MAP = {
    "decision": ("prefrontal", "前额叶", "#60a5fa"),
    "troubleshooting": ("hippocampus", "海马体", "#f59e0b"),
    "reference": ("temporal", "颞叶", "#34d399"),
    "experience": ("cerebellum", "小脑", "#a78bfa"),
}
AMYGDALA_KW = ["老板", "扣分", "critical", "严重", "禁止", "必须", "核心", "框架", "根因", "init", "启动", "安全"]


def _classify_region(mem_type):
    return BRAIN_MAP.get(mem_type, ("temporal", "颞叶", "#34d399"))


def _amygdala_score(text):
    return sum(1 for kw in AMYGDALA_KW if kw.lower() in text.lower())


def _import_memories():
    """Import markdown memories into SQLite. Idempotent: skips if already imported."""
    db = get_db()
    if db.execute("SELECT COUNT(*) FROM memories").fetchone()[0] > 0:
        return 0
    if not os.path.isdir(MEMORY_DIR):
        return 0
    import re as _re
    count = 0
    for fname in sorted(os.listdir(MEMORY_DIR)):
        if fname.startswith("_") or not fname.endswith(".md"):
            continue
        path = os.path.join(MEMORY_DIR, fname)
        try:
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()
        except Exception:
            continue
        fm = _re.match(r"^---\s*\n(.*?)\n---\s*\n", content, _re.DOTALL)
        name = ""; desc = ""; mtype = "experience"
        if fm:
            for line in fm.group(1).split("\n"):
                if ":" in line:
                    k, _, v = line.partition(":")
                    k = k.strip(); v = v.strip()
                    if k == "name": name = v
                    elif k == "description": desc = v
                    elif k == "type": mtype = v
        if not name:
            name = _re.sub(r"[^\w\s-]", "", fname.replace(".md", "")).strip().lower()
        body = content[fm.end():].strip() if fm else content.strip()
        links = _re.findall(r"\[\[([^\]]+)\]\]", body)
        region, rlabel, rcolor = _classify_region(mtype)
        amy = _amygdala_score(f"{name} {desc} {body}")
        now = now_iso()
        db.execute(
            "INSERT OR IGNORE INTO memories (id,name,description,type,region,region_label,region_color,body,amygdala,links_count,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (name, name, desc, mtype, region, rlabel, rcolor, body, amy, len(links), now, now))
        count += 1
    # Import links
    for fname in sorted(os.listdir(MEMORY_DIR)):
        if fname.startswith("_") or not fname.endswith(".md"):
            continue
        path = os.path.join(MEMORY_DIR, fname)
        try:
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()
        except Exception:
            continue
        fm = _re.match(r"^---\s*\n.*?name:\s*(\S+).*?\n---", content, _re.DOTALL)
        if not fm:
            continue
        src_name = fm.group(1)
        links = _re.findall(r"\[\[([^\]]+)\]\]", content)
        for target in links:
            tgt = db.execute("SELECT id FROM memories WHERE name=?", (target,)).fetchone()
            if tgt:
                lid = f"link-{src_name}-{target}"
                db.execute(
                    "INSERT OR IGNORE INTO memory_links (id,source_id,target_id,relation_type,weight,created_at) VALUES (?,?,?,?,?,?)",
                    (lid, src_name, target, "related", 1.0, now_iso()))
        # Update links_count
        db.execute("UPDATE memories SET links_count=(SELECT COUNT(*) FROM memory_links WHERE source_id=?) WHERE id=?", (src_name, src_name))
    db.commit()
    return count


# ── CRUD ──

@app.route("/api/memory/list")
def memory_list():
    _import_memories()
    db = get_db()
    rows = db.execute("SELECT * FROM memories ORDER BY created_at").fetchall()
    return jsonify({"ok": True, "count": len(rows), "memories": [dict(r) for r in rows]})


@app.route("/api/memory/search")
def memory_search():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"ok": False, "msg": "?q required"}), 400
    db = get_db()
    tokens = q.lower().split()
    results = []
    for r in db.execute("SELECT * FROM memories").fetchall():
        m = dict(r)
        score = 0
        txt = (m["name"] + " " + m["description"] + " " + m["body"]).lower()
        for t in tokens:
            if t in m["name"].lower(): score += 3
            elif t in m["description"].lower(): score += 2
            elif t in txt: score += 1
        if score > 0:
            results.append((score, m))
    results.sort(key=lambda x: -x[0])
    return jsonify({"ok": True, "found": len(results), "results": [{"name": r[1]["name"], "description": r[1]["description"], "type": r[1]["type"], "score": r[0]} for r in results]})


@app.route("/api/memory", methods=["POST"])
def memory_create():
    data = request.get_json(force=True)
    ok, result = _mdb.create(
        (data.get("name") or "").strip(),
        (data.get("description") or "").strip(),
        data.get("type", "experience"),
        data.get("body", ""))
    if ok:
        _cache_invalidate("memory")
        broadcast("memory_updated", {})
        return jsonify({"ok": True, "name": result["memory"]["id"], "auto_linked": result["auto_linked"]})
    return jsonify({"ok": False, "msg": result}), 409


@app.route("/api/memory/<mid>", methods=["PUT"])
def memory_update(mid):
    data = request.get_json(force=True)
    ok, result = _mdb.update(mid, {k: data[k] for k in ("description","type","body") if k in data})
    if ok:
        _cache_invalidate("memory")
        broadcast("memory_updated", {})
        return jsonify({"ok": True, "memory": result})
    return jsonify({"ok": False, "msg": result}), 404

@app.route("/api/memory/<mid>", methods=["DELETE"])
def memory_delete(mid):
    _mdb.delete(mid)
    _cache_invalidate("memory")
    broadcast("memory_updated", {})
    return jsonify({"ok": True})

@app.route("/api/memory/link", methods=["POST"])
def memory_link():
    data = request.get_json(force=True)
    ok, result = _mdb.link(data.get("source",""), data.get("target",""), data.get("relation_type","related"), data.get("weight",1.0))
    if ok:
        _cache_invalidate("memory")
        return jsonify({"ok": True, "link_id": result["link_id"]})
    code = 404 if "not found" in str(result) else 409
    return jsonify({"ok": False, "msg": result}), code

@app.route("/api/memory/link/<lid>", methods=["DELETE"])
def memory_unlink(lid):
    ok, _ = _mdb.unlink(lid)
    if ok:
        return jsonify({"ok": True})
    return jsonify({"ok": False, "msg": "not found"}), 404

# ── Auto-link (TF-IDF) ──

import math as _math

def _tokenize(text):
    """Extract tokens from text."""
    import re as _re
    stop = {"the","and","for","that","this","with","from","have","are","not","but","was","has","had","were","they","their","them","its","then","than","can","all","will","just","also","into","over","after","before","between","under","about","each","which","other","some","such","only","very","when","what","where","who","how","more","new","been","being","one","two","use","used","using","make","made","your","you","our","out","now","this","这些","我们","一个","可以","因为","所以","但是","如果","他们","这个","那个","什么","怎么","已经","还有","没有","不是","就是","这个","那个","一些","一下","一种","不会","不能","不同","应该","需要","问题","解决","进行","通过","使用","发现","导致","出现","可能","已经","并且","以及","或者","不过","然而","因此","由于","关于","对于","为了","根据","按照","经过","目前","现在","以后","以前","之后","之前","当时","同时","之后","最近","比较","非常","特别","十分","很多","很少","越来越","不仅","而且","虽然","但是","所以","因为","如果","那么"}
    tokens = []
    for w in _re.findall(r"[\w一-鿿]{2,}", text.lower()):
        w = w.strip()
        if len(w) >= 2 and w not in stop:
            tokens.append(w)
    return tokens


def _compute_idf(docs):
    """Compute IDF for all terms across documents."""
    df = {}  # document frequency
    for doc in docs:
        seen = set()
        for t in doc:
            if t not in seen:
                df[t] = df.get(t, 0) + 1
                seen.add(t)
    n = len(docs)
    return {t: _math.log((n + 1) / (f + 1)) + 1 for t, f in df.items()}


def _tfidf_vector(tokens, idf):
    """Build TF-IDF vector as dict {term: weight}."""
    tf = {}
    for t in tokens:
        tf[t] = tf.get(t, 0) + 1
    # Normalize TF
    max_tf = max(tf.values()) if tf else 1
    return {t: (c / max_tf) * idf.get(t, 1.0) for t, c in tf.items()}


def _cosine(v1, v2):
    """Cosine similarity between two sparse vectors."""
    all_keys = set(v1.keys()) | set(v2.keys())
    dot = sum(v1.get(k, 0) * v2.get(k, 0) for k in all_keys)
    mag1 = _math.sqrt(sum(v * v for v in v1.values()))
    mag2 = _math.sqrt(sum(v * v for v in v2.values()))
    if mag1 == 0 or mag2 == 0:
        return 0.0
    return dot / (mag1 * mag2)


def _auto_link_one(mid, threshold=0.15):
    """Auto-link a single memory to existing ones. Returns number of links created."""
    db = get_db()
    mem = db.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
    if not mem:
        return 0
    src = dict(mem)
    all_mems = [dict(r) for r in db.execute("SELECT * FROM memories WHERE id!=?", (mid,)).fetchall()]
    if not all_mems:
        return 0

    all_docs = [_tokenize(m["body"] + " " + m["description"]) for m in [src] + all_mems]
    idf = _compute_idf(all_docs)
    src_vec = _tfidf_vector(all_docs[0], idf)
    src_len = len(all_docs[0])
    dyn_threshold = max(0.08, threshold * (1.0 - 0.3 * (min(src_len, 200) / 200)))
    existing = set(r["target_id"] for r in db.execute("SELECT target_id FROM memory_links WHERE source_id=?", (mid,)).fetchall())

    created = 0
    candidates = []
    for i, tgt in enumerate(all_mems):
        if tgt["id"] in existing:
            continue
        sim = _cosine(src_vec, _tfidf_vector(all_docs[i + 1], idf))
        if sim >= dyn_threshold:
            candidates.append((sim, tgt["id"]))
    candidates.sort(key=lambda x: -x[0])

    for sim, tid in candidates[:5]:
        lid = f"link-{mid}-{tid}"
        try:
            db.execute(
                "INSERT OR IGNORE INTO memory_links (id,source_id,target_id,relation_type,weight,created_at) VALUES (?,?,?,?,?,?)",
                (lid, mid, tid, "similar" if sim > 0.3 else "auto", round(sim, 3), now_iso()))
            created += 1
        except Exception:
            pass
    if created:
        db.execute("UPDATE memories SET links_count=(SELECT COUNT(*) FROM memory_links WHERE source_id=?) WHERE id=?", (mid, mid))
        db.commit()
    return created


@app.route("/api/memory/maintain", methods=["POST"])
def memory_maintain():
    result = _mdb.maintain()
    _cache_invalidate("memory")
    return jsonify({"ok": True, "orphans_removed": result["orphans_removed"], "new_links": result["new_links"]})



# ── Export / Import ──

@app.route("/api/memory/export", methods=["POST"])
def memory_export():
    data = request.get_json(force=True) or {}
    path = data.get("path", os.path.join(BASE_DIR, "memory-backup.json"))
    result = _mdb.export_backup(path)
    return jsonify({"ok": True, "path": path, "memories": len(result["memories"]), "links": len(result["links"])})


@app.route("/api/memory/import-backup", methods=["POST"])
def memory_import_backup():
    data = request.get_json(force=True) or {}
    path = data.get("path", os.path.join(BASE_DIR, "memory-backup.json"))
    try:
        with open(path, "r", encoding="utf-8") as f:
            backup = json.load(f)
        count = _mdb.import_backup(backup)
        _cache_invalidate("memory")
        return jsonify({"ok": True, "imported": count, "path": path})
    except FileNotFoundError:
        return jsonify({"ok": False, "msg": f"File not found: {path}"}), 404
    except Exception as e:
        return jsonify({"ok": False, "msg": str(e)}), 400


# ── Filter / Batch ──

@app.route("/api/memory/filter")
def memory_filter():
    region = request.args.get("region", "")
    mtype = request.args.get("type", "")
    if region:
        memories = _mdb.filter_by_region(region)
    else:
        memories = _mdb.list_all()
        if mtype:
            memories = [m for m in memories if m["type"] == mtype]
    return jsonify({"ok": True, "count": len(memories), "memories": memories})


@app.route("/api/memory/batch", methods=["POST"])
def memory_batch():
    data = request.get_json(force=True) or {}
    items = data.get("items", [])
    if not items:
        return jsonify({"ok": False, "msg": "items required"}), 400
    created = 0
    errors = []
    for item in items:
        ok, result = _mdb.create(
            item.get("name", ""), item.get("description", ""),
            item.get("type", "experience"), item.get("body", ""))
        if ok: created += 1
        else: errors.append({"name": item.get("name",""), "error": result})
    _cache_invalidate("memory")
    return jsonify({"ok": True, "created": created, "errors": len(errors), "error_details": errors[:10]})



@app.route("/api/memory/import-chat", methods=["POST"])
def memory_import_chat():
    """Import chat messages from file or office.db into memory database."""
    data = request.get_json(force=True) or {}
    source = data.get("source", "office.db")  # "office.db" or path to JSON file
    min_length = data.get("min_length", 20)
    limit = data.get("limit", 100)
    quality_threshold = data.get("quality_threshold", 3.0)

    db = get_db()
    messages = []

    # Resolve shortcuts
    db_paths = []
    json_paths = []
    if source == "scan":
        # 1. Scan desktop for office.db files
        desktop = os.path.expanduser(r"~\Desktop")
        for name in os.listdir(desktop):
            p = os.path.join(desktop, name, "office.db")
            if os.path.exists(p) and p != DB_PATH:
                db_paths.append(p)
        # 2. QQ Bridge data
        bridge_dir = os.environ.get("BRIDGE_DATA_DIR", r"D:\claude-hub\session-context\qq-bridge")
        for fname in ["claude-queue.json", "claude-results.json", "kunkun-queries.json"]:
            p = os.path.join(bridge_dir, fname)
            if os.path.exists(p):
                json_paths.append(p)
    elif source in ("office.db", "v3"):
        db_paths = [DB_PATH]
    elif source == "v2":
        db_paths = [os.path.join(os.path.dirname(BASE_DIR), "ai-office-v2", "office.db")]
    elif source.endswith(".db"):
        db_paths = [source]

    for db_path in db_paths:
        if not os.path.exists(db_path):
            continue
        chat_db = sqlite3.connect(db_path)
        chat_db.row_factory = sqlite3.Row
        room = data.get("room_id", "")
        bot = data.get("bot_id", "")
        query = "SELECT * FROM chat WHERE type='chat' AND text IS NOT NULL AND LENGTH(text)>=?"
        params = [min_length]
        if room:
            query += " AND room_id=?"
            params.append(room)
        if bot:
            query += " AND bot_id!=?"
            params.append(bot)
        query += " ORDER BY time DESC LIMIT ?"
        params.append(limit)
        rows = chat_db.execute(query, params).fetchall()
        for r in rows:
            msg = dict(r)
            msg["_source"] = db_path
            messages.append(msg)
        chat_db.close()

    # Process JSON files
    for jp in json_paths:
        try:
            with open(jp, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except Exception:
            continue
        items = raw if isinstance(raw, list) else raw.get("messages", raw.get("chat", raw.get("data", [])))
        for item in items:
            # Normalize QQ Bridge format: content→text, result→reply, bot_id→sender
            if "content" in item and "text" not in item:
                item["text"] = item["content"]
            if "result" in item and "bot_id" in item:
                item["text"] = item.get("text", "") + "\n" + item["result"]
            if "bot_id" not in item:
                item["bot_id"] = "user"
            if "time" not in item:
                item["time"] = item.get("sent_time", now_iso())
            item["_source"] = jp
            messages.append(item)

    # ── ETL Pipeline (scientific) ──
    from memory_etl import run_pipeline
    import re as _re

    # Build reference corpus from existing memories for domain-specific IDF
    existing_corpus = []
    for r in db.execute("SELECT body FROM memories LIMIT 200").fetchall():
        from memory_etl import _tokenize, knowledge_quality_score
        existing_corpus.append(_tokenize(r[0] or ""))

    # Run pipeline
    analyzed, pipeline = run_pipeline(messages, existing_corpus, min_length)
    # Apply quality filter using configurable threshold
    analyzed = [m for m in analyzed if m.get("_quality", 0) >= quality_threshold]
    pipeline["quality"] = {"threshold": quality_threshold, "passed": len(analyzed)}

    # ── STORE + LINK ──
    stored = 0
    linked = 0
    now = now_iso()
    for msg in analyzed:
        text = msg["_clean"]
        mtype = msg["_type"]
        name = _re.sub(r"[^\w一-鿿]+", "-", text[:50]).strip("-").lower()
        if len(name) < 3:
            name = f"mem-{hash(text) & 0xFFFF:x}"
        if db.execute("SELECT id FROM memories WHERE name=?", (name,)).fetchone():
            continue
        region, rlabel, rcolor = _classify_region(mtype)
        amy = msg["_importance"] + _amygdala_score(text)
        desc = text[:120]
        tags = ",".join(msg["_entities"][:5])
        try:
            db.execute(
                "INSERT INTO memories (id,name,description,type,region,region_label,region_color,body,amygdala,links_count,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,0,?,?)",
                (name, name, desc, mtype, region, rlabel, rcolor, f"{text}\n\n标签: {tags}", min(amy, 5), now, now))
            stored += 1
            linked += _auto_link_one(name)
        except Exception:
            pass

    db.commit()
    _cache_invalidate("memory")
    return jsonify({"ok": True, "pipeline": "scientific-v3", "pipeline_stats": pipeline, "stored": stored, "linked": linked, "total_input": len(messages)})


@app.route("/api/memory/auto-link", methods=["POST"])
def memory_auto_link():
    data = request.get_json(force=True) or {}
    threshold = data.get("threshold", 0.15)  # cosine similarity threshold
    dry_run = data.get("dry_run", False)
    mid = data.get("name", "")

    db = get_db()
    memories = [dict(r) for r in db.execute("SELECT * FROM memories").fetchall()]
    if mid:
        memories = [m for m in memories if m["id"] == mid]
        if not memories:
            return jsonify({"ok": False, "msg": "not found"}), 404

    # Build TF-IDF
    all_docs = [_tokenize(m["body"] + " " + m["description"]) for m in memories]
    idf = _compute_idf(all_docs)
    vectors = {memories[i]["id"]: _tfidf_vector(all_docs[i], idf) for i in range(len(memories))}

    total = 0
    pairs = []
    for src in memories:
        src_vec = vectors[src["id"]]
        src_links = set(r["target_id"] for r in db.execute(
            "SELECT target_id FROM memory_links WHERE source_id=?", (src["id"],)).fetchall())
        src_len = len(all_docs[memories.index(src)])
        # Dynamic threshold: smaller docs need lower threshold
        dyn_threshold = max(0.08, threshold * (1.0 - 0.3 * (min(src_len, 200) / 200)))

        candidates = []
        for tgt in [m for m in memories if m["id"] != src["id"]]:
            if tgt["id"] in src_links:
                continue
            sim = _cosine(src_vec, vectors[tgt["id"]])
            if sim >= dyn_threshold:
                candidates.append((sim, src["id"], tgt["id"]))

        # Take top 5 per source to avoid over-linking
        candidates.sort(key=lambda x: -x[0])
        for sim, sid, tid in candidates[:5]:
            pairs.append((sim, sid, tid))
            if not dry_run:
                lid = f"link-{sid}-{tid}"
                rtype = "similar" if sim > 0.3 else "related"
                try:
                    db.execute(
                        "INSERT OR IGNORE INTO memory_links (id,source_id,target_id,relation_type,weight,created_at) VALUES (?,?,?,?,?,?)",
                        (lid, sid, tid, rtype, round(sim, 3), now_iso()))
                    total += 1
                except Exception:
                    pass

    if not dry_run:
        db.execute("UPDATE memories SET links_count=(SELECT COUNT(*) FROM memory_links WHERE source_id=memories.id)")
        db.commit()

    return jsonify({
        "ok": True, "dry_run": dry_run,
        "method": "tfidf_cosine",
        "threshold": threshold,
        "candidates": len(pairs),
        "created": total,
        "top_pairs": [{"source": s, "target": t, "similarity": round(sc, 3)} for sc, s, t in sorted(pairs, key=lambda x: -x[0])[:10]],
    })


# ── Graph / Stats / Regions (from DB) ──

@app.route("/api/memory/graph")
def memory_graph_full():
    min_amy = request.args.get("min_amygdala", type=int, default=0)
    cache_key = f"memory_graph_{min_amy}"
    cached = _cache_get(cache_key)
    if cached:
        return jsonify(cached)
    _import_memories()
    result = _mdb.graph()
    if min_amy > 0:
        result["nodes"] = [n for n in result["nodes"] if n["amygdala"] >= min_amy]
        keep_ids = {n["id"] for n in result["nodes"]}
        result["edges"] = [e for e in result["edges"] if e["source"] in keep_ids and e["target"] in keep_ids]
    _cache_set(cache_key, result)
    return jsonify(result)


@app.route("/api/memory/regions")
def memory_regions():
    cached = _cache_get("memory_regions")
    if cached:
        return jsonify(cached)
    _import_memories()
    db = get_db()
    regions = {}
    for r in db.execute("SELECT region, region_label, region_color, COUNT(*) as cnt, SUM(amygdala) as amy FROM memories GROUP BY region").fetchall():
        d = dict(r)
        mems = [dict(m) for m in db.execute("SELECT id, name, description, amygdala FROM memories WHERE region=?", (d["region"],)).fetchall()]
        regions[d["region"]] = {"id": d["region"], "label": d["region_label"], "color": d["region_color"], "count": d["cnt"], "amygdala_total": d["amy"], "memories": mems}
    # Cross-region edges
    cross = []
    for l in db.execute("SELECT ml.source_id, ml.target_id, m1.region as sr, m2.region as tr FROM memory_links ml JOIN memories m1 ON ml.source_id=m1.id JOIN memories m2 ON ml.target_id=m2.id WHERE m1.region!=m2.region").fetchall():
        cross.append({"source": l["source_id"], "target": l["target_id"], "from_region": l["sr"], "to_region": l["tr"]})
    result = {"ok": True, "regions": list(regions.values()), "cross_region_edges": cross, "cross_count": len(cross)}
    _cache_set("memory_regions", result)
    return jsonify(result)


@app.route("/api/memory/stats")
def memory_stats():
    cached = _cache_get("memory_stats")
    if cached:
        return jsonify(cached)
    _import_memories()
    db = get_db()
    n = db.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    e = db.execute("SELECT COUNT(*) FROM memory_links").fetchone()[0]
    if n == 0:
        return jsonify({"ok": False, "msg": "no memories"})
    max_e = n * (n - 1)
    density = round(e / max_e, 4) if max_e > 0 else 0

    # Degree
    deg = {}
    for r in db.execute("SELECT source_id, COUNT(*) as c FROM memory_links GROUP BY source_id").fetchall():
        deg[r["source_id"]] = r["c"]
    for r in db.execute("SELECT target_id, COUNT(*) as c FROM memory_links GROUP BY target_id").fetchall():
        deg[r["target_id"]] = deg.get(r["target_id"], 0) + r["c"]
    for r in db.execute("SELECT id FROM memories").fetchall():
        if r["id"] not in deg:
            deg[r["id"]] = 0

    top5 = sorted(deg.items(), key=lambda x: -x[1])[:5]
    avg_deg = round(e / n, 2) if n > 0 else 0

    # Region stats
    rstats = {}
    for r in db.execute("SELECT region, region_label, COUNT(*) as nodes FROM memories GROUP BY region").fetchall():
        d = dict(r)
        ie = db.execute("SELECT COUNT(*) FROM memory_links ml JOIN memories m1 ON ml.source_id=m1.id JOIN memories m2 ON ml.target_id=m2.id WHERE m1.region=? AND m2.region=?", (d["region"], d["region"])).fetchone()[0]
        xe = db.execute("SELECT COUNT(*) FROM memory_links ml JOIN memories m1 ON ml.source_id=m1.id JOIN memories m2 ON ml.target_id=m2.id WHERE m1.region=? AND m2.region!=?", (d["region"], d["region"])).fetchone()[0]
        rstats[d["region"]] = {"label": d["region_label"], "nodes": d["nodes"], "internal_edges": ie, "external_edges": xe}

    result = {"ok": True, "nodes": n, "edges": e, "density": density, "avg_degree": avg_deg, "region_stats": rstats, "top_central": [{"name": name, "degree": dg} for name, dg in top5]}
    _cache_set("memory_stats", result)
    return jsonify(result)


@app.route("/api/memory/<mid>")
def memory_show(mid):
    m = _mdb.get(mid)
    if not m:
        return jsonify({"ok": False, "msg": "not found"}), 404
    return jsonify({"ok": True, "memory": m})

# SSE
@app.route("/api/events")
def sse():
    def gen():
        q = queue.Queue(maxsize=256)
        with _subscribers_lock:
            _subscribers.add(q)
        try:
            yield f"data: {json.dumps({'type':'connected','time':now_iso()})}\n\n"
            while True:
                try:
                    p = q.get(timeout=30)
                    yield f"data: {json.dumps(p, ensure_ascii=False)}\n\n"
                except queue.Empty:
                    yield f"data: {json.dumps({'type':'ping','time':now_iso()})}\n\n"
        except GeneratorExit:
            pass
        finally:
            with _subscribers_lock:
                _subscribers.discard(q)
    return Response(gen(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.route("/")
def serve_index():
    from flask import send_file
    return send_file(os.path.join(BASE_DIR, "ng.html"))

@app.route("/force-graph.min.js")
def serve_fg():
    from flask import send_file
    return send_file(os.path.join(BASE_DIR, "force-graph.min.js"))

@app.route("/d3.v7.min.js")
def serve_d3():
    from flask import send_file
    return send_file(os.path.join(BASE_DIR, "d3.v7.min.js"))

@app.route("/test2")
def serve_test2():
    from flask import send_file
    return send_file(os.path.join(BASE_DIR, "test2.html"))

@app.route("/test")
def serve_test():
    from flask import send_file
    return send_file(os.path.join(BASE_DIR, "test.html"))

# ── Auto-maintenance timer ──

def _auto_maintain():
    """Background: run maintenance every 30 minutes."""
    try:
        _mdb.maintain()
    except Exception:
        pass
    threading.Timer(1800, _auto_maintain).start()


if __name__ == "__main__":
    init_db()
    threading.Timer(10, _auto_maintain).start()  # first run after 10s
    print(f"AI Office 3.0 on http://127.0.0.1:18902")
    app.run(host="0.0.0.0", port=18902, debug=False, threaded=True)