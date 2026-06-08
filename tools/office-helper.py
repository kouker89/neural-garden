"""AI Office helper — update task status, add chat messages via Flask API."""
import json
import sys
import urllib.request

BASE = "http://127.0.0.1:18902"


def api(method, path, body=None):
    """Call Flask API and return parsed JSON."""
    url = BASE + path
    data = json.dumps(body).encode("utf-8") if body else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return {"ok": False, "msg": str(e)}


def _safe_print(obj):
    """Print JSON safely, falling back to ascii on encoding errors."""
    try:
        print(json.dumps(obj, ensure_ascii=False))
    except UnicodeEncodeError:
        print(json.dumps(obj, ensure_ascii=True))


def task_status(task_id, status):
    """Update task status via API."""
    result = api("PATCH", f"/api/tasks/{task_id}", {"status": status})
    _safe_print(result)


def add_chat(bot_id, text, room_id="", task_id=""):
    """Add a chat message via API."""
    result = api("POST", "/api/chat", {
        "bot_id": bot_id,
        "text": text,
        "type": "bot_msg",
        "room_id": room_id,
        "task_id": task_id,
    })
    _safe_print(result)


def claim_task(task_id, bot_id):
    """Claim a task (atomic)."""
    result = api("POST", f"/api/tasks/{task_id}/claim", {"bot_id": bot_id})
    _safe_print(result)


def assign_task(task_id, bot_id):
    """Assign a task to a bot."""
    result = api("POST", f"/api/tasks/{task_id}/assign", {"to_bot": bot_id})
    _safe_print(result)


def list_tasks(filter_type="all", bot_id=""):
    """List tasks from /api/state, optionally filtered."""
    result = api("GET", "/api/state")
    if not result.get("ok", True):
        _safe_print(result)
        return
    tasks = result.get("tasks", [])
    if filter_type == "pending":
        tasks = [t for t in tasks if t.get("status") == "pending"]
    elif filter_type == "mine" and bot_id:
        tasks = [t for t in tasks if t.get("to_bot") == bot_id and t.get("status") != "completed"]
    elif filter_type == "in_progress":
        tasks = [t for t in tasks if t.get("status") == "in_progress"]
    _safe_print({"ok": True, "tasks": tasks, "count": len(tasks)})


def stale_tasks():
    """Get stale tasks that need attention."""
    result = api("GET", "/api/tasks/stale")
    _safe_print(result)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python office-helper.py <cmd> [args...]")
        print("  status <task_id> <status>")
        print("  chat <bot_id> <text> [room_id] [task_id]")
        print("  claim <task_id> <bot_id>")
        print("  assign <task_id> <bot_id>")
        print("  tasks [--pending|--mine <bot_id>|--in-progress]")
        print("  stale")
        sys.exit(1)

    cmd = sys.argv[1]
    if cmd == "status" and len(sys.argv) >= 4:
        task_status(sys.argv[2], sys.argv[3])
    elif cmd == "chat" and len(sys.argv) >= 4:
        add_chat(sys.argv[2], sys.argv[3],
                 sys.argv[4] if len(sys.argv) > 4 else "",
                 sys.argv[5] if len(sys.argv) > 5 else "")
    elif cmd == "claim" and len(sys.argv) >= 4:
        claim_task(sys.argv[2], sys.argv[3])
    elif cmd == "assign" and len(sys.argv) >= 4:
        assign_task(sys.argv[2], sys.argv[3])
    elif cmd == "tasks":
        filt = "all"
        bid = ""
        args = sys.argv[2:]
        for i, a in enumerate(args):
            if a == "--pending":
                filt = "pending"
            elif a == "--mine" and i + 1 < len(args):
                filt = "mine"
                bid = args[i + 1]
            elif a == "--in-progress":
                filt = "in_progress"
        list_tasks(filt, bid)
    elif cmd == "stale":
        stale_tasks()
    else:
        print(json.dumps({"ok": False, "msg": "invalid command"}))
