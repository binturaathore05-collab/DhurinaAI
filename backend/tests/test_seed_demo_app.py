"""The test APK (built from `main`) calls itself teacher "demo" (app/assets/teacher/teacher.json). The free Render server
wipes its database on every restart and runs seed.py again, so seed.py must create "demo" too — otherwise the app gets
"Unknown teacher app" and no OTP is sent (found by the owner, 29 Nov 2026).
"""
import importlib
import json
import os
import pathlib
import subprocess
import sys

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

BACKEND = pathlib.Path(__file__).resolve().parents[1]
APP_JSON = BACKEND.parent / "app" / "assets" / "teacher" / "teacher.json"


def _seed(db_path):
    env = {**os.environ, "DATABASE_PATH": str(db_path), "LLM_API_KEY": ""}
    r = subprocess.run([sys.executable, "seed.py"], cwd=BACKEND, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr


@pytest.fixture
def seeded(tmp_path, monkeypatch):
    db_path = tmp_path / "seed.db"
    _seed(db_path)
    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    monkeypatch.setenv("NOTES_DIR", str(tmp_path / "notes"))
    monkeypatch.setenv("LLM_API_KEY", "")
    import app.config, app.main
    importlib.reload(app.config)
    main = importlib.reload(app.main)
    return main, db_path


def test_the_test_apk_teacher_id_is_demo():
    assert json.loads(APP_JSON.read_text(encoding="utf-8"))["teacherId"] == "demo"


def test_seed_creates_the_demo_app_with_plans_and_a_note(seeded):
    main, _ = seeded
    t = main.db.one("SELECT * FROM teachers WHERE id = 'demo'")
    assert t is not None and t["name"] == "Subhash Sir" and t["subject"] == "Rajasthan History"
    assert main.db.one("SELECT COUNT(*) AS n FROM plans WHERE teacher_id = 'demo'")["n"] >= 1
    assert main.db.one("SELECT COUNT(*) AS n FROM kb_chunks WHERE teacher_id = 'demo'")["n"] >= 1
    assert main.db.one("SELECT 1 FROM teachers WHERE id = 'subhash'")   # the old one stays


def test_seed_can_run_again_without_doubles(seeded):
    main, db_path = seeded
    before = main.db.one("SELECT COUNT(*) AS n FROM kb_chunks WHERE teacher_id = 'demo'")["n"]
    _seed(db_path)
    assert main.db.one("SELECT COUNT(*) AS n FROM teachers WHERE id = 'demo'")["n"] == 1
    assert main.db.one("SELECT COUNT(*) AS n FROM kb_chunks WHERE teacher_id = 'demo'")["n"] == before


def test_after_a_restart_the_test_apk_gets_an_otp_and_can_study(seeded):
    """Full flow on a freshly seeded server: app info → OTP → login → ask Sir (Hindi) → answer."""
    main, _ = seeded
    sent = []
    main.otp.sms_sender = lambda phone, msg: sent.append(msg)
    c = TestClient(main.app)
    h = {"X-Teacher-Id": "demo"}
    assert c.get("/teacher", headers=h).status_code == 200
    assert c.post("/auth/otp", json={"phone": "9876543210"}, headers=h).status_code == 200
    import re
    code = re.search(r"\d{6}", sent[-1]).group()
    r = c.post("/auth/verify", json={"phone": "9876543210", "code": code}, headers=h)
    assert r.status_code == 200
    h["Authorization"] = "Bearer " + r.json()["token"]
    ans = c.post("/class/ask", json={"question": "महाराणा प्रताप का घोड़ा कौन था?"}, headers=h)
    assert ans.status_code == 200 and ans.json()["type"]


def test_unknown_app_is_still_refused(seeded):
    main, _ = seeded
    c = TestClient(main.app)
    assert c.post("/auth/otp", json={"phone": "9876543210"}, headers={"X-Teacher-Id": "nobody"}).status_code == 404
    assert c.post("/auth/otp", json={"phone": "9876543210"}, headers={"X-Teacher-Id": "डेमो".encode()}).status_code == 404
