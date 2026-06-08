"""Watch AI Office ai-events.log for messages relevant to a specific bot.
Usage: python watch-ai-office.py --bot <bot_name> --bot-id <bot_id>
Outputs matching JSON lines to stdout for Monitor tool.
Also sends periodic heartbeat to keep bot online status.
"""
import os
import sys
import json
import time
import argparse
import threading
import urllib.request

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

parser = argparse.ArgumentParser()
parser.add_argument("--bot", type=str, required=True, help="Bot name to watch for")
parser.add_argument("--bot-id", type=str, required=True, help="Bot ID to match")
args = parser.parse_args()

LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "ai-events.log")
API_BASE = "http://127.0.0.1:18902"

bot_name = args.bot
bot_id = args.bot_id

BATCH_INTERVAL = 30  # seconds — buffer events before pushing to Monitor


def send_heartbeat():
    """POST /api/heartbeat to keep bot_status.online=1."""
    try:
        data = json.dumps({"bot_id": bot_id, "activity": "monitoring"}).encode("utf-8")
        req = urllib.request.Request(f"{API_BASE}/api/heartbeat", data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        urllib.request.urlopen(req, timeout=5)
    except Exception:
        pass  # Server may not be running yet, ignore silently


def heartbeat_loop():
    """Send heartbeat every 30 seconds."""
    while True:
        send_heartbeat()
        time.sleep(30)


# Start heartbeat thread
hb_thread = threading.Thread(target=heartbeat_loop, daemon=True)
hb_thread.start()

# Wait for log file to exist
while not os.path.exists(LOG_FILE):
    time.sleep(0.5)

last_pos = os.path.getsize(LOG_FILE)
buffer = []
buffer_start = time.time()

while True:
    try:
        current_size = os.path.getsize(LOG_FILE)
        if current_size > last_pos:
            with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as f:
                f.seek(last_pos)
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        evt = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                    evt_bot = evt.get("bot_id", "")
                    evt_text = evt.get("text", "")
                    evt_type = evt.get("type", "")
                    evt_event = evt.get("_event", "")

                    # Show ALL meaningful events (skip ping/connected noise)
                    # This allows passive "overhearing" of all project discussions
                    relevant = (
                        evt_event and evt_event not in ("ping", "connected")
                    )
                    if relevant:
                        buffer.append(line)
            last_pos = os.path.getsize(LOG_FILE)

        # Flush buffered events every BATCH_INTERVAL seconds
        if buffer and (time.time() - buffer_start >= BATCH_INTERVAL):
            for evt in buffer:
                sys.stdout.write(evt + "\n")
            sys.stdout.flush()
            buffer = []
            buffer_start = time.time()

        time.sleep(0.5)
    except FileNotFoundError:
        time.sleep(1)
    except Exception as e:
        sys.stderr.write(f"watch err: {e}\n")
        time.sleep(1)
