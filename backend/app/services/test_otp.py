"""Testing helper (owner, 29 Nov 2026): "Show login codes" on Admin → Security.

While it is on, every OTP that is sent (student login, new number, parent consent, parent dashboard) is also kept in
plain text for 5 minutes so the Super Admin can read it on the admin page instead of the server logs. Off by default.
Turning it off deletes every kept code. It must be off before launch: anyone with the Super Admin login could then log
in as any student.
"""
import json
import time

from ..db import Database
from .accounts import OTP_TTL_SECONDS

KEY = "test_otp"
MAX_ROWS = 50
_KINDS = {
    "otp_sms": "Student login",
    "parent_sms": "Parent consent",
    "parent_login_sms": "Parent dashboard login",
}


def kind_label(template: str) -> str:
    return _KINDS.get(template or "", "Login code")


def status(db: Database) -> dict:
    row = db.one("SELECT value FROM platform_settings WHERE key = ?", (KEY,))
    try:
        saved = json.loads(row["value"]) if row else {}
    except ValueError:
        saved = {}
    return {"on": bool(saved.get("on")), "since": saved.get("since"), "by": saved.get("by")}


def is_on(db: Database) -> bool:
    return status(db)["on"]


def set_on(db: Database, on: bool, by: str, now: float | None = None) -> dict:
    value = {"on": bool(on), "since": (now or time.time()) if on else None, "by": (by or "")[:200]}
    db.execute("INSERT INTO platform_settings (key, value) VALUES (?, ?) "
               "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (KEY, json.dumps(value)))
    if not on:
        db.execute("DELETE FROM test_otp_codes")
    return status(db)


def record(db: Database, teacher_id: str, phone: str, code: str, template: str, now: float | None = None) -> None:
    """Keep this code for the admin page, only while the switch is on. A newer code for the same number replaces it."""
    if not is_on(db):
        return
    now = now or time.time()
    teacher_id = (teacher_id or "")[:100]
    db.execute("DELETE FROM test_otp_codes WHERE teacher_id = ? AND phone = ?", (teacher_id, phone))
    db.execute("INSERT INTO test_otp_codes (teacher_id, phone, code, kind, at, expires_at) VALUES (?, ?, ?, ?, ?, ?)",
               (teacher_id, phone, code, kind_label(template), now, now + OTP_TTL_SECONDS))


def recent(db: Database, now: float | None = None) -> list[dict]:
    """Codes that still work, newest first (at most 50). Old ones are deleted. Nothing while the switch is off."""
    now = now or time.time()
    db.execute("DELETE FROM test_otp_codes WHERE expires_at <= ?", (now,))
    if not is_on(db):
        return []
    rows = db.all("SELECT teacher_id, phone, code, kind, at, expires_at FROM test_otp_codes "
                  "ORDER BY at DESC, id DESC LIMIT ?", (MAX_ROWS,))
    return [{"teacher_id": r["teacher_id"], "phone": r["phone"], "code": r["code"], "kind": r["kind"],
             "at": r["at"], "expires_in": int(r["expires_at"] - now)} for r in rows]
