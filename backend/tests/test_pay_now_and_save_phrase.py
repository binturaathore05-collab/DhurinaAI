"""Found in the 12 Dec 2026 user test: Pay Now crashed with a server error when Razorpay couldn't be reached or had
no keys, and Roman Hinglish "save kar do" didn't save notes (only Devanagari "सेव कर दो" did)."""
import importlib
import re
import urllib.error

import pytest

from app.db import Database
from app.services import accounts, payments
from app.services.tutor import is_save_command

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402


# ---------- "save kar do" by voice or text ----------

@pytest.mark.parametrize("text", ["Sir isko save kar do", "save kardo", "Sir notes save karo", "isko save kar lo",
                                  "SAVE KAR DO!!", "sir, save kar do please"])
def test_roman_hinglish_save_phrases_save_notes(text):
    assert is_save_command(text), text


@pytest.mark.parametrize("text", ["What are musical notes?", "paani kaise save kare", "How do we save water?",
                                  "", "save", "कर दो", "x" * 5000])
def test_questions_that_only_mention_save_are_still_questions(text):
    assert not is_save_command(text), text


# ---------- Pay Now ----------

class Keys:
    platform_linked_account, platform_commission_percent = "", 20
    razorpay_key_id, razorpay_key_secret, razorpay_webhook_secret = "rzp_test", "sec", "wh"


class NoKeys(Keys):
    razorpay_key_id, razorpay_key_secret = "", ""


@pytest.fixture
def db(tmp_path):
    return Database(str(tmp_path / "t.db"))


def _student_with_plan(db, amount=99900):
    db.execute("INSERT INTO teachers (id, name, subject) VALUES ('t1', 'Sir', 'History')")
    db.execute("INSERT INTO plans (id, teacher_id, name, amount_paise, duration_days) VALUES ('p1', 't1', 'Monthly', ?, 30)",
               (amount,))
    return accounts.get_or_create_student(db, "t1", "+919876543210")


def _never_called(*a):
    raise AssertionError("Razorpay must not be called")


def test_no_keys_gives_a_clear_message_and_calls_nobody(db):
    sid = _student_with_plan(db)
    with pytest.raises(payments.PaymentUnavailable, match="not set up"):
        payments.start_checkout(db, sid, "p1", NoKeys, order_creator=_never_called)
    assert db.one("SELECT COUNT(*) AS n FROM payments")["n"] == 0


def test_free_plan_price_gives_a_clear_message(db):
    sid = _student_with_plan(db, amount=0)
    with pytest.raises(payments.PaymentUnavailable, match="price"):
        payments.start_checkout(db, sid, "p1", Keys, order_creator=_never_called)


@pytest.mark.parametrize("error", [urllib.error.URLError("down"), TimeoutError("slow"), OSError("tunnel 403"),
                                   urllib.error.HTTPError("u", 401, "Unauthorized", {}, None)])
def test_razorpay_down_or_refusing_gives_a_clear_message(db, error):
    sid = _student_with_plan(db)

    def failing(*a):
        raise error
    with pytest.raises(payments.PaymentUnavailable, match="try again"):
        payments.start_checkout(db, sid, "p1", Keys, order_creator=failing)
    assert db.one("SELECT COUNT(*) AS n FROM payments")["n"] == 0


def test_razorpay_answer_without_order_id_gives_a_clear_message(db):
    sid = _student_with_plan(db)
    with pytest.raises(payments.PaymentUnavailable, match="try again"):
        payments.start_checkout(db, sid, "p1", Keys, order_creator=lambda *a: {"error": {"code": "BAD_REQUEST_ERROR"}})


def test_hindi_plan_name_still_works(db):
    sid = _student_with_plan(db)
    db.execute("UPDATE plans SET name = 'मासिक योजना' WHERE id = 'p1'")
    out = payments.start_checkout(db, sid, "p1", Keys, order_creator=lambda *a: {"id": "order_H"})
    assert out["plan_name"] == "मासिक योजना" and out["order_id"] == "order_H"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "api.db"))
    monkeypatch.setenv("NOTES_DIR", str(tmp_path / "notes"))
    monkeypatch.setenv("LLM_API_KEY", "")
    for k in ("RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET"):
        monkeypatch.delenv(k, raising=False)
    import app.config, app.main
    importlib.reload(app.config)
    main = importlib.reload(app.main)
    main.db.execute("INSERT INTO teachers (id, name, subject) VALUES ('demo', 'Demo Teacher', 'History')")
    main.db.execute("INSERT INTO plans (id, teacher_id, name, amount_paise, duration_days) "
                    "VALUES ('demo-monthly', 'demo', 'Monthly', 9900, 30)")
    sent = []
    main.otp.sms_sender = lambda phone, msg: sent.append(msg)
    c = TestClient(main.app, raise_server_exceptions=False)
    c.headers["X-Teacher-Id"] = "demo"
    assert c.post("/auth/otp", json={"phone": "9876543210"}).status_code == 200
    code = re.search(r"\d{6}", sent[-1]).group()
    c.headers["Authorization"] = "Bearer " + c.post("/auth/verify", json={"phone": "9876543210", "code": code}).json()["token"]
    c.main = main
    return c


def test_pay_now_without_keys_is_a_clear_503_not_a_crash(client):
    r = client.post("/pay/checkout", json={"plan_id": "demo-monthly"})
    assert r.status_code == 503 and "not set up" in r.json()["detail"]


def test_pay_now_when_razorpay_cannot_be_reached_is_a_clear_503(client, monkeypatch):
    client.main.db.execute("UPDATE teachers SET razorpay_key_id = 'rzp_test' WHERE id = 'demo'")
    monkeypatch.setattr(client.main.payments, "unseal", lambda v: "sec")

    def down(*a, **k):
        raise urllib.error.URLError("network down")
    monkeypatch.setattr(client.main.payments.urllib.request, "urlopen", down)
    r = client.post("/pay/checkout", json={"plan_id": "demo-monthly"})
    assert r.status_code == 503 and "try again" in r.json()["detail"]


def test_unknown_plan_is_still_404(client):
    assert client.post("/pay/checkout", json={"plan_id": "nope"}).status_code == 404
