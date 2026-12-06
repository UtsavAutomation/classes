#!/usr/bin/env python3
"""
Classes LMS class fetcher — Python port of the Activepieces 'Untitled' flow
Code step (TypeScript, inspected read-only 2026-12-03, nothing changed there).

Reads today's classes from the LMS Supabase backend and builds the same
morning summary message that goes to Telegram.

Secrets are NEVER in this file. They come from a .env file on the host only:
  LMS_SUPABASE_URL      e.g. https://<project>.supabase.co
  LMS_SUPABASE_ANON_KEY  Supabase anon (publishable) key
  LMS_EMAIL              LMS login email
  LMS_PASSWORD           LMS login password
Stdlib only (urllib) — no pip dependencies.

Usage:
  python3 lms_fetch.py               # prints JSON {date, classes, summary}
  python3 lms_fetch.py --summary     # prints only the summary text
"""
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
TENANT = "mro"
# No Teams link exists for mock tests — the LMS assessments portal is the
# join/open link (user 2026-12-05, sent the URL himself).
ASSESSMENTS_PORTAL_URL = "https://lms.manavrachnaonline.com/mro/assessments/portal?tab=upcoming"


def load_env(path=None):
    """Load KEY=VALUE lines from a .env file into os.environ (no overwrite)."""
    candidates = []
    if path:
        candidates.append(path)
    candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
    candidates.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".env"))
    for p in candidates:
        p = os.path.normpath(p)
        if not os.path.isfile(p):
            continue
        with open(p) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip().strip('"').strip("'")
                os.environ.setdefault(k, v)
        return p
    return None


def _req(method, url, headers=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode() or "null")


class LMS:
    def __init__(self):
        self.base = os.environ.get("LMS_SUPABASE_URL", "").rstrip("/")
        self.anon = os.environ.get("LMS_SUPABASE_ANON_KEY", "")
        self.email = os.environ.get("LMS_EMAIL", "")
        self.password = os.environ.get("LMS_PASSWORD", "")
        def _missing(v):
            return (not v) or v.strip().startswith("<")
        if _missing(self.base) or _missing(self.anon) or _missing(self.email) or _missing(self.password):
            raise SystemExit(
                "Missing LMS_SUPABASE_URL / LMS_SUPABASE_ANON_KEY / "
                "LMS_EMAIL / LMS_PASSWORD in .env — stopping, no login attempted."
            )
        self.token = None
        self.uid = None

    def login(self):
        url = f"{self.base}/auth/v1/token?grant_type=password"
        out = _req("POST", url, {"apikey": self.anon},
                   {"email": self.email, "password": self.password})
        self.token = out.get("access_token")
        self.uid = (out.get("user") or {}).get("id")
        if not self.token or not self.uid:
            raise SystemExit("Portal login failed: no access_token / user id returned.")

    def get(self, table, qs, tenant=False):
        params = dict(qs)
        if tenant:
            params["tenant_code"] = "eq.mro"
        url = f"{self.base}/rest/v1/{table}?{urllib.parse.urlencode(params)}"
        out = _req("GET", url, {
            "apikey": self.anon,
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
        })
        return out if isinstance(out, list) else []

    def _in(self, values):
        return "in.(" + ",".join(str(v) for v in values) + ")"


def to_iso(today, value):
    """Bare 'HH:MM' -> today'T'HH:MM:00+05:30; keep an ISO value as-is."""
    if not value:
        return None
    v = str(value).strip()
    if re.match(r"^\d{1,2}:\d{2}(:\d{2})?$", v):
        hhmm = v if len(v.split(":")) == 3 else v + ":00"
        v = f"{today}T{hhmm}"
    if not (v.endswith("Z") or re.search(r"[+-]\d{2}:\d{2}$", v)):
        v += "+05:30"
    try:
        return datetime.fromisoformat(v).isoformat()
    except ValueError:
        return None


def fetch_today_assessments(lms=None, today=None):
    """Return [{'subject','startTime','endTime','duration_minutes',
    'total_points','meetingLink','kind':'assessment'}] for today's
    published, active assessments (e.g. mock tests) from the LMS
    'assessments' table — the Upcoming Examinations section.

    Verified 2026-12-05: 'MOCK EXAMINATION - JULY 26' on 2026-12-06,
    10:30-11:00 UTC = 4:00-4:30 PM IST, 30 min, 70 marks, proctored.
    start_time in the table is UTC ISO; to_iso keeps the tz, and _fmt_time
    / live_watcher convert to IST. No Teams/meeting link exists for
    assessments — the portal URL is the open link.
    """
    lms = lms or LMS()
    if lms.token is None:
        lms.login()
    now_ist = datetime.now(timezone.utc).astimezone(IST)
    today = today or now_ist.strftime("%Y-%m-%d")
    next_day = (datetime.strptime(today, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
    rows = lms.get("assessments",
                   {"select": "id,title,start_time,end_time,duration_minutes,total_points,passing_score",
                    "is_published": "eq.true",
                    "is_active": "eq.true",
                    "start_time": f"gte.{today}T00:00:00+05:30",
                    "end_time": f"lt.{next_day}T00:00:00+05:30",
                    "order": "start_time.asc",
                    "limit": "20"})
    out = []
    for r in rows:
        start = to_iso(today, r.get("start_time"))
        end = to_iso(today, r.get("end_time"))
        if not start:
            continue
        out.append({
            "subject": (r.get("title") or "Mock Test").strip(),
            "startTime": start,
            "endTime": end,
            "duration_minutes": r.get("duration_minutes"),
            "total_points": r.get("total_points"),
            "passing_score": r.get("passing_score"),
            "meetingLink": ASSESSMENTS_PORTAL_URL,
            "kind": "assessment",
        })
    out.sort(key=lambda c: c["startTime"] or "")
    return out


def fetch_today_classes(lms=None, today=None):
    """Return {'date': 'YYYY-MM-DD', 'classes': [...]} — same logic as the TS code."""
    lms = lms or LMS()
    if lms.token is None:
        lms.login()
    now_ist = datetime.now(timezone.utc).astimezone(IST)
    today = today or now_ist.strftime("%Y-%m-%d")

    prof = lms.get("student_academic_profiles",
                   {"select": "program_id,current_semester,enrollment_year",
                    "user_id": f"eq.{lms.uid}", "limit": "1"})
    profile = prof[0] if prof else {}
    up = lms.get("user_profiles",
                 {"select": "registration_number,full_name",
                  "id": f"eq.{lms.uid}", "limit": "1"})
    user = up[0] if up else {}
    reg = str(user.get("registration_number") or "").upper()
    parts = [re.sub(r"[^A-Z0-9]", "", p) for p in reg.split("/")]
    intake = None
    for p in parts:
        if p.startswith("JAN"):
            intake = "JAN"
        elif p.startswith("JUL") or p.startswith("Y"):
            intake = "JUL"
    cohort = None
    if profile.get("enrollment_year"):
        cohort = {"year": profile["enrollment_year"],
                  "intake": intake or "UNSPECIFIED"}

    pc = lms.get("program_courses",
                 {"select": "course_id,cohort_year,cohort_intake",
                  "program_id": f"eq.{profile.get('program_id')}",
                  "semester_number": f"eq.{profile.get('current_semester') or 1}"})
    if cohort:
        exact = [r for r in pc if r.get("cohort_year") == cohort["year"]
                 and r.get("cohort_intake") == cohort["intake"]]
        year_only = [r for r in pc if r.get("cohort_year") == cohort["year"]]
        null_cohort = [r for r in pc if r.get("cohort_year") is None]
        pc = exact or year_only or null_cohort
    program_course_ids = [r["course_id"] for r in pc if r.get("course_id")]

    courses = lms.get("courses",
                      {"select": "id,is_elective,course_classification",
                       "id": lms._in(program_course_ids)}) if program_course_ids else []
    elective_ids = {c["id"] for c in courses
                    if c.get("is_elective") or c.get("course_classification") == "elective"}

    offerings = lms.get("course_offerings",
                        {"select": "id,course_id",
                         "course_id": lms._in(program_course_ids)}, tenant=True) \
        if program_course_ids else []
    offering_ids = [o["id"] for o in offerings if o.get("course_id") not in elective_ids]

    enrolled = lms.get("student_enrollments",
                       {"select": "course_offering_id",
                        "student_id": f"eq.{lms.uid}",
                        "status": "eq.enrolled"}, tenant=True)
    enrolled_ids = [e["course_offering_id"] for e in enrolled if e.get("course_offering_id")]
    offering_by_id = {o["id"]: o for o in offerings}
    for oid in enrolled_ids:
        o = offering_by_id.get(oid)
        if o and o.get("course_id") in program_course_ids and oid not in offering_ids:
            offering_ids.append(oid)

    sessions = []
    if offering_ids:
        sessions = lms.get("course_sessions",
                           {"select": "*",
                            "course_offering_id": lms._in(offering_ids),
                            "session_date": f"eq.{today}",
                            "order": "start_time.asc"})
    if not sessions and enrolled_ids:
        off2 = lms.get("course_offerings",
                       {"select": "id,course_id,faculty_id",
                        "id": lms._in(enrolled_ids)}, tenant=True)
        if program_course_ids:
            off2 = [o for o in off2 if o.get("course_id") in program_course_ids]
        by_course = {}
        for o in off2:
            c = o.get("course_id")
            if c not in by_course or (o.get("faculty_id") and not by_course[c].get("faculty_id")):
                by_course[c] = o
        fallback_ids = [o["id"] for o in by_course.values()]
        if fallback_ids:
            sessions = lms.get("course_sessions",
                               {"select": "*",
                                "course_offering_id": lms._in(fallback_ids),
                                "session_date": f"eq.{today}",
                                "order": "start_time.asc"})
            offering_ids = fallback_ids

    if not sessions:
        return {"date": today, "classes": [],
                "assessments": fetch_today_assessments(lms, today)}

    sess_offering_ids = sorted({s.get("course_offering_id") for s in sessions if s.get("course_offering_id")})
    details = lms.get("course_offerings",
                      {"select": "id,courses:course_id(title,code),user_profiles:faculty_id(full_name)",
                       "id": lms._in(sess_offering_ids)}) if sess_offering_ids else []
    detail_by_id = {}
    for d in details:
        course = d.get("courses") or {}
        fac = d.get("user_profiles") or {}
        detail_by_id[d["id"]] = {
            "title": course.get("title") or "",
            "code": course.get("code") or "",
            "teacher": fac.get("full_name") or "",
        }

    classes, seen = [], set()
    for s in sessions:
        if str(s.get("session_type") or "").lower() == "break":
            continue
        det = detail_by_id.get(s.get("course_offering_id"), {})
        subject = (s.get("session_title") or det.get("title") or det.get("code") or "Class")
        subject = re.sub(r"\s+session\s*$", "", subject, flags=re.I).strip() or "Class"
        start = to_iso(today, s.get("start_time"))
        end = to_iso(today, s.get("end_time"))
        key = (det.get("code") or s.get("course_offering_id"), start, end)
        if key in seen:
            continue
        seen.add(key)
        classes.append({
            "subject": subject,
            "code": det.get("code") or "",
            "startTime": start,
            "endTime": end,
            "room": s.get("room") or s.get("room_number") or "",
            "teacher": det.get("teacher") or "",
            "meetingLink": s.get("meeting_link") or "",
        })
    classes.sort(key=lambda c: c["startTime"] or "")
    return {"date": today, "classes": classes,
            "assessments": fetch_today_assessments(lms, today)}


def shorten_meeting_link(url):
    """DO NOT shorten Teams links — return them untouched.

    Tried 2026-12-03: stripping ?context=... from
    teams.microsoft.com/l/meetup-join/ links (243 -> 117 chars). A curl test
    looked fine — both forms returned HTTP 302 to the Teams launcher — but
    the user tap-tested on his phone: NOT A SINGLE shortened link opened
    Teams, while all full links worked. The ?context= (tenant + organiser
    ids) is required by the Teams client to actually join, even though the
    server still redirects without it. So: full links only, always. Never
    re-apply any shortening to meeting links without the user tap-testing it.
    """
    return url


def _fmt_time(iso):
    if not iso:
        return ""
    dt = datetime.fromisoformat(iso).astimezone(IST)
    h = dt.hour % 12 or 12
    return f"{h}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def build_summary(data):
    """Exact message format from the Activepieces Code step."""
    today = data["date"]
    dt = datetime.strptime(today, "%Y-%m-%d")
    day_label = dt.strftime("%A, %-d %B") if sys.platform != "win32" else dt.strftime("%A, %#d %B")
    classes = data.get("classes") or []
    assessments = data.get("assessments") or []
    msg = f"☀️ Good morning Coders!\n📅 {day_label}\n"
    if not classes and not assessments:
        msg += "\n🎉 No classes today! Enjoy your free day 😎"
    else:
        if classes:
            n = len(classes)
            msg += f"\n📚 You have {n} class{'es' if n != 1 else ''} today"
            for i, c in enumerate(classes, 1):
                msg += f"\n\n{i}. {c['subject']}"
                if c.get("teacher"):
                    msg += f"\n👩‍🏫 {c['teacher']}"
                msg += f"\n🕒 {_fmt_time(c['startTime'])} – {_fmt_time(c['endTime'])}"
                if c.get("meetingLink"):
                    msg += f"\n🎥 Join Now: {c['meetingLink']}"
                elif c.get("room"):
                    msg += f"\n📍 {c['room']}"
        if assessments:
            n = len(assessments)
            sep = "\n\n" if classes else "\n"
            msg += f"{sep}📝 You have {n} mock test{'s' if n != 1 else ''} today"
            for i, a in enumerate(assessments, 1):
                msg += f"\n\n{i}. {a['subject']}"
                msg += f"\n🕒 {_fmt_time(a['startTime'])} – {_fmt_time(a['endTime'])}"
                details = []
                if a.get("duration_minutes"):
                    details.append(f"{a['duration_minutes']} minutes")
                if a.get("total_points"):
                    details.append(f"{a['total_points']} marks")
                if details:
                    msg += f"\n⏱️ {' • '.join(details)}"
                if a.get("meetingLink"):
                    msg += f"\n🔗 Open Test: {a['meetingLink']}"
    now = datetime.now(timezone.utc)
    upcoming = any(c.get("startTime") and datetime.fromisoformat(c["startTime"]) > now
                   for c in classes + assessments)
    if classes or assessments:
        if classes and assessments:
            msg += ("\n\n🔔 I'll ping you again when each class goes live, and when your mock test starts."
                    if upcoming else
                    "\n\nℹ️ All of today's classes and tests have already started.")
        elif assessments:
            msg += ("\n\n🔔 I'll ping you again when your mock test goes live."
                    if upcoming else
                    "\n\nℹ️ Your mock test has already started.")
        else:
            msg += ("\n\n🔔 I'll ping you again when each class goes live."
                    if upcoming else
                    "\n\nℹ️ All of today's classes have already started.")
    return msg


if __name__ == "__main__":
    load_env()
    data = fetch_today_classes()
    data["summary"] = build_summary(data)
    if "--summary" in sys.argv:
        print(data["summary"])
    else:
        print(json.dumps(data, indent=2))
