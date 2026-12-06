#!/usr/bin/env python3
"""
Live class-start alert: runs every minute (cron) on class days.

Reads the class list cached by send_morning.py (state/classes_today.json);
if the cache is missing or for another date, fetches fresh from LMS.
For each class, fires 1 minute BEFORE its startTime
(start-1min <= now < start+1min IST, 2-min window so a slightly late cron
run still catches it), sends once: 'your class is live, join now' + subject /
teacher / meetingLink (or room if no link). Each class fires once per day —
sent keys are recorded in state/sent_live.json.

No live/is_live flag exists in the LMS data (verified in the Activepieces
inspection), so this is time-based on start_time, exactly as planned.
Safe guards: no group JID -> exit; bridge down/not linked -> log and exit;
BRIDGE_DRY_RUN=1 -> log only, and do NOT mark as sent.
"""
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lms_fetch import load_env, fetch_today_classes, build_summary, IST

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


def fmt_time(iso):
    if not iso:
        return ""
    dt = datetime.fromisoformat(iso).astimezone(IST)
    h = dt.hour % 12 or 12
    return f"{h}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def live_message(c):
    if c.get("kind") == "assessment":
        msg = "🔴 Your mock test is live now! Open now\n\n"
        msg += f"{c['subject']}"
        if c.get("startTime"):
            msg += f"\n🕒 {fmt_time(c['startTime'])}"
            if c.get("endTime"):
                msg += f" – {fmt_time(c['endTime'])}"
        details = []
        if c.get("duration_minutes"):
            details.append(f"{c['duration_minutes']} minutes")
        if c.get("total_points"):
            details.append(f"{c['total_points']} marks")
        if details:
            msg += f"\n⏱️ {' • '.join(details)}"
        if c.get("meetingLink"):
            msg += f"\n🔗 Open Test: {c['meetingLink']}"
        else:
            msg += "\n(No link in LMS for this test.)"
        return msg
    msg = "🔴 Your class is live now! Join now\n\n"
    msg += f"{c['subject']}"
    if c.get("startTime"):
        msg += f"\n🕒 {fmt_time(c['startTime'])}"
        if c.get("endTime"):
            msg += f" – {fmt_time(c['endTime'])}"
    if c.get("teacher"):
        msg += f"\n👩‍🏫 {c['teacher']}"
    if c.get("meetingLink"):
        msg += f"\n🎥 Join Now: {c['meetingLink']}"
    elif c.get("room"):
        msg += f"\n📍 Room: {c['room']}"
    else:
        msg += "\n(No join link in LMS for this class.)"
    return msg


def main():
    global BRIDGE_URL
    load_env()
    BRIDGE_URL = os.environ.get("BRIDGE_URL", "http://127.0.0.1:3001")
    os.makedirs(STATE_DIR, exist_ok=True)
    today = datetime.now(timezone.utc).astimezone(IST).strftime("%Y-%m-%d")
    cache_path = os.path.join(STATE_DIR, "classes_today.json")
    data = None
    if os.path.isfile(cache_path):
        try:
            data = json.load(open(cache_path))
        except Exception:
            data = None
    if not data or data.get("date") != today:
        log("Cache missing/stale — fetching today's classes from LMS.")
        data = fetch_today_classes()
        data["summary"] = build_summary(data)
        with open(cache_path, "w") as f:
            json.dump(data, f, indent=2)
    if not data.get("classes") and not data.get("assessments"):
        return 0
    sent_path = os.path.join(STATE_DIR, "sent_live.json")
    sent = {"date": today, "sent": []}
    if os.path.isfile(sent_path):
        try:
            s = json.load(open(sent_path))
            if s.get("date") == today:
                sent = s
        except Exception:
            pass
    group_jid = os.environ.get("WHATSAPP_GROUP_JID", "").strip()
    now = datetime.now(timezone.utc)
    fired = []
    items = list(data.get("classes") or []) + list(data.get("assessments") or [])
    for c in items:
        if not c.get("startTime"):
            continue
        start = datetime.fromisoformat(c["startTime"])
        key = f"{c.get('kind') or 'class'}|{c.get('code') or c['subject']}|{c['startTime']}"
        if key in sent["sent"]:
            continue
        if start - timedelta(minutes=1) <= now < start + timedelta(minutes=1):
            if not group_jid:
                log(f"Would fire live for {c['subject']} — no WHATSAPP_GROUP_JID, not sent.")
                continue
            text = live_message(c)
            if os.environ.get("BRIDGE_DRY_RUN") == "1":
                log(f"BRIDGE_DRY_RUN=1 — would send live alert:\n{text}")
                continue
            try:
                out = bridge_send(group_jid, text)
            except Exception as e:
                log(f"Live alert for {c['subject']} failed ({type(e).__name__}: {e}) — will retry next minute.")
                continue
            log(f"Live alert sent for {c['subject']}: {out}")
            sent["sent"].append(key)
            fired.append(key)
    if fired:
        with open(sent_path, "w") as f:
            json.dump(sent, f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
