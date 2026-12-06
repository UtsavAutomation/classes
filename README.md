# Classes — WhatsApp classes alert bot for your class

Built 2026-12-03, user-approved on voice call. Port of the Activepieces
'Untitled' flow Code step (inspected read-only, nothing changed there).

## No AI — properly manual bot
This is a manual, rule-based bot. There is no AI in it — no AI model, no
chatbot, no auto-reply, no learning, and no AI API calls anywhere in the code.
It only does two fixed things on a timer: fetch today's classes from the LMS
and send the fixed morning summary and live alerts, exactly as written in
`lms_fetch.py`, `send_morning.py`, and `live_watcher.py`. It never reads or
answers incoming messages.

## The two alerts
1. **Morning, 07:00 IST daily** — `send_morning.py` (cron `30 1 * * *` UTC).
   Fetches today's classes from LMS Supabase, builds the exact same summary
   (`☀️ Good morning, Coders! …`), caches the class list in
   `state/classes_today.json`, and sends it via the local bridge to the
   WhatsApp class group. Telegram via Activepieces keeps running as-is.
2. **Live, at each class start** — `live_watcher.py` (cron every minute,
   02:00–13:00 UTC = 07:30–18:30 IST). Time-based on `startTime` — there is
   NO live/is_live flag in the LMS data. Sends once per class:
   `🔴 Your class is live now! Join now` + subject / teacher / meetingLink
   (or room if no link). Sent classes are recorded in `state/sent_live.json`
   so each fires once.

## Files
- `lms_fetch.py` — LMS port (stdlib only). Login + the same tables/filters
  as Activepieces: student_academic_profiles, user_profiles,
  program_courses, courses, course_offerings, student_enrollments,
  course_sessions (session_date=today, order start_time.asc, fallback
  re-fetch). Skips `break` sessions, de-duplicates, `meetingLink` is the
  ONLY join-link field.
- `send_morning.py`, `live_watcher.py` — the two alerts (see guards below).
- `bridge/` — minimal Baileys sender (Node). HTTP API on 127.0.0.1:3001
  only: `GET /status`, `GET /qr`, `POST /send` (X-Api-Key). No message is
  ever sent on startup — only on an explicit local `/send` call.
- `.env.example` — placeholders only. Real secrets live in `.env` on the
  host only (chmod 600), never in code/chat/memory.

## Safety guards (both scripts)
- No `WHATSAPP_GROUP_JID` in .env → log and exit, nothing sent.
- Bridge not linked / not reachable → log and exit, nothing sent.
- `BRIDGE_DRY_RUN=1` → log the message instead of sending.
- Live watcher never sends blind: it only fires for a class in today's
  cached list, once, in its start minute.

## Host
NEW 'classes-alerts' VM (Always Free VM.Standard.E2.1.Micro, Ubuntu 24.04,
ap-mumbai-1 AD-1) — being created in Oracle Cloud Console 2026-12-03 21:53 IST
after the user asked to delete the old host and create a fresh one.
Deploy with `../deploy_to_oracle.sh <user@new-ip> <keyfile>` once its public
IP, username and SSH key are known. Lightweight install only: no Docker /
Postgres / Redis. Bridge systemd unit caps memory at 256M.
NOTE: an earlier dormant copy of these files was copied to tg-dhan-trader
(/home/ubuntu/classes-alerts/, 2026-12-03 21:52 IST) before the host decision
changed. Nothing was installed or started there — no Node, no service, no
crons — and the Dhan listener was untouched. That copy is stale; do not
activate it. Remove it only if the user agrees.

## Secrets still needed (host .env only, via secure entry)
- `LMS_SUPABASE_URL`, `LMS_SUPABASE_ANON_KEY`, `LMS_EMAIL`, `LMS_PASSWORD`
  — same values as the Activepieces Code step (password + anon key are
  currently hardcoded in plain text there; on the VPS they go in .env only).
- `WHATSAPP_GROUP_JID` — the 40–42 person class group JID (`<id>@g.us`),
  filled in after the BSNL number is confirmed as a member.
- `USER_MAIN_JID` — user's main number for the 1:1 test DM.
- `BRIDGE_API_KEY` — generated on the host at deploy time.

## Linking (QR, no OTP)
1. `curl http://127.0.0.1:3001/status` on the host (or via SSH tunnel).
2. `GET /qr` → data-URL → user scans from the BSNL phone (Linked Devices).
3. Test order: bridge up → 1:1 DM to user's main number only → group test
   ONLY after explicit user approval → then the 07:00 cron sends live.
   Telegram keeps running in parallel for ≥3 days as fallback.

## Crons on the host (UTC; IST = UTC+5:30)
```
30 1 * * *  /home/ubuntu/classes-alerts/send_morning.py >> /home/ubuntu/classes-alerts/morning.log 2>&1
* 2-13 * * * /home/ubuntu/classes-alerts/live_watcher.py >> /home/ubuntu/classes-alerts/live.log 2>&1
```
Scripts are executable python3 with a shebang; .env is loaded from the
script directory.
