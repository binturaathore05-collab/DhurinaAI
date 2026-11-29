"""Testing helper (owner, 29 Nov 2026): while testing, the Super Admin can switch on "Show login codes" (Admin →
Security). Then every OTP that is sent is also shown on that page for 5 minutes, so testers don't need the Render
logs. Off by default; turning it off deletes every saved code. Must be off before launch.
"""
import importlib
import re
import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app.services import test_otp  # noqa: E402


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("NOTES_DIR", str(tmp_path / "notes"))
    monkeypatch.setenv("LLM_API_KEY", "")
    import app.config, app.main
    importlib.reload(app.config)
    main = importlib.reload(app.main)
    main.db.execute("INSERT INTO teachers (id, name, subject) VALUES ('demo', 'Demo Teacher', 'History')")
    from app.services import admin_auth
    admin_auth.create_admin(main.db, "owner@x.in", "Passw0rd1", "Owner", "owner")
    client = TestClient(main.app)
    client.main = main
    client.sent = []
    main.otp.sms_sender = lambda phone, msg: client.sent.append(msg)
    client.owner = _login(client, "owner@x.in", "Passw0rd1")
    return client


def _login(c, email, pw):
    r = c.post("/admin/api/login", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def _member(c, role):
    r = c.post("/admin/api/team", json={"email": f"{role}@x.in", "name": role.title(), "role": role}, headers=c.owner)
    assert r.status_code == 200, r.text
    tmp = r.json()["temp_password"]
    h = _login(c, f"{role}@x.in", tmp)
    assert c.post("/admin/api/password", json={"current_password": tmp, "new_password": "Mine2026x"}, headers=h).status_code == 200
    return _login(c, f"{role}@x.in", "Mine2026x")


STUDENT = {"X-Teacher-Id": "demo"}


def _ask_otp(c, phone="9876543210"):
    r = c.post("/auth/otp", json={"phone": phone}, headers=STUDENT)
    assert r.status_code == 200, r.text
    return re.search(r"\d{6}", c.sent[-1]).group()


def _turn(c, on, headers=None):
    return c.put("/admin/api/test-otp", json={"on": on}, headers=headers or c.owner)


# ---------- unit: the service ----------

def test_off_by_default_and_nothing_is_kept(c):
    db = c.main.db
    assert test_otp.is_on(db) is False
    test_otp.record(db, "demo", "+919876543210", "123456", "otp_sms")
    assert test_otp.recent(db) == []
    assert db.one("SELECT COUNT(*) AS n FROM test_otp_codes")["n"] == 0


def test_record_and_show_when_on(c):
    db = c.main.db
    test_otp.set_on(db, True, "owner@x.in")
    test_otp.record(db, "demo", "+919876543210", "123456", "otp_sms", now=1000.0)
    rows = test_otp.recent(db, now=1010.0)
    assert len(rows) == 1
    r = rows[0]
    assert r["code"] == "123456" and r["phone"] == "+919876543210" and r["teacher_id"] == "demo"
    assert r["kind"] == "Student login"
    assert 0 < r["expires_in"] <= 300


def test_kind_labels_for_every_otp():
    assert test_otp.kind_label("otp_sms") == "Student login"
    assert test_otp.kind_label("parent_sms") == "Parent consent"
    assert test_otp.kind_label("parent_login_sms") == "Parent dashboard login"
    assert test_otp.kind_label("something_new") == "Login code"     # unknown → a safe general label
    assert test_otp.kind_label("") == "Login code"


def test_codes_older_than_5_minutes_are_hidden_and_removed(c):
    db = c.main.db
    test_otp.set_on(db, True, "owner@x.in")
    test_otp.record(db, "demo", "+919876543210", "111111", "otp_sms", now=1000.0)
    test_otp.record(db, "demo", "+919876543211", "222222", "otp_sms", now=1200.0)
    rows = test_otp.recent(db, now=1000.0 + 301)
    assert [r["code"] for r in rows] == ["222222"]
    assert db.one("SELECT COUNT(*) AS n FROM test_otp_codes")["n"] == 1


def test_newest_first_and_at_most_50(c):
    db = c.main.db
    test_otp.set_on(db, True, "owner@x.in")
    for i in range(60):
        test_otp.record(db, "demo", f"+9198765{i:05d}", f"{i:06d}", "otp_sms", now=1000.0 + i)
    rows = test_otp.recent(db, now=1100.0)
    assert len(rows) == 50
    assert rows[0]["code"] == "000059" and rows[-1]["code"] == "000010"


def test_turning_off_deletes_every_saved_code(c):
    db = c.main.db
    test_otp.set_on(db, True, "owner@x.in")
    test_otp.record(db, "demo", "+919876543210", "123456", "otp_sms")
    test_otp.set_on(db, False, "owner@x.in")
    assert db.one("SELECT COUNT(*) AS n FROM test_otp_codes")["n"] == 0
    assert test_otp.recent(db) == []


def test_status_remembers_who_and_when(c):
    db = c.main.db
    test_otp.set_on(db, True, "owner@x.in", now=5000.0)
    s = test_otp.status(db)
    assert s == {"on": True, "since": 5000.0, "by": "owner@x.in"}
    test_otp.set_on(db, False, "owner@x.in")
    assert test_otp.status(db)["on"] is False


def test_hindi_and_odd_text_is_stored_as_is_and_long_text_is_cut(c):
    db = c.main.db
    test_otp.set_on(db, True, "सुपर@एडमिन.भारत")
    test_otp.record(db, "शिक्षक-१", "+919876543210", "654321", "otp_sms")
    test_otp.record(db, "x" * 5000, "+919876543211", "777777", "otp_sms")
    rows = test_otp.recent(db)
    assert rows[1]["teacher_id"] == "शिक्षक-१"
    assert len(rows[0]["teacher_id"]) <= 100
    assert test_otp.status(db)["by"] == "सुपर@एडमिन.भारत"


# ---------- API ----------

def test_api_off_shows_no_codes_and_otp_is_not_kept(c):
    _ask_otp(c)
    d = c.get("/admin/api/test-otp", headers=c.owner).json()
    assert d["on"] is False and d["codes"] == []
    assert c.main.db.one("SELECT COUNT(*) AS n FROM test_otp_codes")["n"] == 0


def test_full_flow_login_with_the_code_from_the_admin_page(c):
    """Switch on → student asks for an OTP → the code is on the admin page → it logs the student in → class works."""
    assert _turn(c, True).json()["on"] is True
    c.post("/auth/otp", json={"phone": "98765 43210"}, headers=STUDENT)
    d = c.get("/admin/api/test-otp", headers=c.owner).json()
    assert d["on"] is True and d["by"] == "owner@x.in"
    assert len(d["codes"]) == 1
    row = d["codes"][0]
    assert row["phone"] == "+919876543210" and row["kind"] == "Student login" and row["teacher_id"] == "demo"
    assert row["code"] == re.search(r"\d{6}", c.sent[-1]).group()
    r = c.post("/auth/verify", json={"phone": "9876543210", "code": row["code"]}, headers=STUDENT)
    assert r.status_code == 200
    h = {**STUDENT, "Authorization": "Bearer " + r.json()["token"]}
    ans = c.post("/class/ask", json={"question": "अकबर कौन था?"}, headers=h)
    assert ans.status_code == 200 and ans.json()["type"]


def test_a_new_otp_replaces_the_old_one_on_the_page(c):
    _turn(c, True)
    _ask_otp(c)
    # the app allows a new code only after 30 seconds (A6 limit), so the second code is sent the same way, directly
    c.main.otp.send("demo", "Demo Teacher", "9876543210")
    second = re.search(r"\d{6}", c.sent[-1]).group()
    codes = c.get("/admin/api/test-otp", headers=c.owner).json()["codes"]
    assert codes[0]["code"] == second
    assert len([x for x in codes if x["phone"] == "+919876543210"]) == 1   # only the code that still works


def test_switch_off_from_the_api_clears_the_page(c):
    _turn(c, True)
    _ask_otp(c)
    assert _turn(c, False).json()["on"] is False
    d = c.get("/admin/api/test-otp", headers=c.owner).json()
    assert d["on"] is False and d["codes"] == []
    _ask_otp(c, "9876543211")
    assert c.get("/admin/api/test-otp", headers=c.owner).json()["codes"] == []


def test_only_the_super_admin(c):
    for role in ("safety", "technical", "support", "auditor"):
        h = _member(c, role)
        assert c.get("/admin/api/test-otp", headers=h).status_code == 403, role
        assert _turn(c, True, h).status_code == 403, role
    assert c.get("/admin/api/test-otp").status_code == 401
    assert c.put("/admin/api/test-otp", json={"on": True}).status_code == 401
    assert test_otp.is_on(c.main.db) is False


def test_students_and_parents_cannot_reach_it(c):
    _turn(c, True)
    code = _ask_otp(c)
    tok = c.post("/auth/verify", json={"phone": "9876543210", "code": code}, headers=STUDENT).json()["token"]
    assert c.get("/admin/api/test-otp", headers={"Authorization": "Bearer " + tok}).status_code == 401


def test_bad_input_is_refused(c):
    assert c.put("/admin/api/test-otp", json={}, headers=c.owner).status_code == 422
    assert c.put("/admin/api/test-otp", json={"on": "हाँ"}, headers=c.owner).status_code == 422
    assert c.put("/admin/api/test-otp", json={"on": "x" * 10000}, headers=c.owner).status_code == 422
    assert test_otp.is_on(c.main.db) is False


def test_every_admin_page_knows_it_is_on_for_the_red_warning(c):
    assert c.get("/admin/api/me", headers=c.owner).json()["test_otp_on"] is False
    _turn(c, True)
    assert c.get("/admin/api/me", headers=c.owner).json()["test_otp_on"] is True
    h = _member(c, "auditor")
    assert c.get("/admin/api/me", headers=h).json()["test_otp_on"] is True   # everyone sees the warning


def test_codes_never_land_in_the_audit_log(c):
    _turn(c, True)
    code = _ask_otp(c)
    c.get("/admin/api/test-otp", headers=c.owner)
    rows = c.main.db.all("SELECT details FROM admin_audit")
    assert rows and all(code not in (x["details"] or "") for x in rows)
    assert c.main.db.one("SELECT COUNT(*) AS n FROM admin_audit WHERE path = '/admin/api/test-otp' AND method = 'PUT'")["n"] == 1


def test_login_still_works_if_saving_the_test_code_fails(c, monkeypatch):
    """Database trouble in the helper must never stop a real student from getting the OTP."""
    _turn(c, True)
    def broken(*a, **k):
        raise RuntimeError("database is down")
    monkeypatch.setattr(test_otp, "record", broken)
    code = _ask_otp(c)
    assert c.post("/auth/verify", json={"phone": "9876543210", "code": code}, headers=STUDENT).status_code == 200


def test_parent_dashboard_otp_is_shown_too(c):
    """The parent dashboard sends its code only to a parent on record; with one on record it shows as its own kind."""
    _turn(c, True)
    c.main.otp.send(c.main.parents.OTP_NAMESPACE, "LiveTeach", "9123456789", "parent_login_sms")
    codes = c.get("/admin/api/test-otp", headers=c.owner).json()["codes"]
    assert codes[0]["kind"] == "Parent dashboard login" and codes[0]["phone"] == "+919123456789"
    assert codes[0]["code"] == re.search(r"\d{6}", c.sent[-1]).group()
