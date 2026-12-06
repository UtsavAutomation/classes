#!/usr/bin/env python3
"""
Morning alert (07:00 IST daily): fetch today's classes from LMS, build the
same summary as the Activepieces flow, cache the class list for the live
watcher, and send the summary via the local WhatsApp bridge to the class group.

Safe guards (no message is ever sent blind):
- If WHATSAPP_GROUP_JID is empty in .env -> log and exit 0, no send.
- If the bridge is not linked / not reachable -> log and exit 0, no send.
- If BRIDGE_DRY_RUN=1 -> log the message instead of sending (test mode).
Telegram keeps running via Activepieces in parallel — this does not touch it.
"""
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lms_fetch import load_env, fetch_today_classes, build_summary

BASE = os.path.dirname(os.path.abspath(__file__))
STATE_DIR = os.path.join(BASE, "state")
BRIDGE_URL = os.environ.get("BRIDGE_URL", "http://127.0.0.1:3001")


def log(msg):
    print(msg, flush=True)


def bridge_send(to, text):
    api_key = os.environ.get("BRIDGE_API_KEY", "")
    req = urllib.request.Request(
        f"{BRIDGE_URL}/send",
        data=json.dumps({"to": to, "text": text}).encode(),
        method="POST",
    )
    req.add_header("Content-Type", "application/json")
    if api_key:
        req.add_header("X-Api-Key", api_key)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode() or "{}")


def main():
    global BRIDGE_URL
    load_env()
    BRIDGE_URL = os.environ.get("BRIDGE_URL", "http://127.0.0.1:3001")
    group_jid = os.environ.get("WHATSAPP_GROUP_JID", "").strip()
    data = fetch_today_classes()
    data["summary"] = build_summary(data)
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(os.path.join(STATE_DIR, "classes_today.json"), "w") as f:
        json.dump(data, f, indent=2)
    sent_path = os.path.join(STATE_DIR, "sent_live.json")
    sent = {}
    if os.path.isfile(sent_path):
        try:
            sent = json.load(open(sent_path))
        except Exception:
            sent = {}
    if sent.get("date") != data["date"]:
        with open(sent_path, "w") as f:
            json.dump({"date": data["date"], "sent": []}, f)
    log(f"Morning: {data['date']} — {len(data.get('classes') or [])} class(es), "
        f"{len(data.get('assessments') or [])} mock test(s).")
    if not group_jid:
        log("WHATSAPP_GROUP_JID not set in .env — cached only, nothing sent.")
        return 0
    if os.environ.get("BRIDGE_DRY_RUN") == "1":
        log("BRIDGE_DRY_RUN=1 — would send to group:\n" + data["summary"])
        return 0
    try:
        out = bridge_send(group_jid, data["summary"])
    except Exception as e:
        log(f"Bridge send failed ({type(e).__name__}: {e}) — nothing sent, "
            "Telegram via Activepieces is still the fallback.")
        return 0
    log(f"Bridge send result: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
