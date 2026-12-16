import pytest
from pathlib import Path

from app.config import settings
from app.services.email_service import EmailService
from tests.helpers import auth, make_user

API = "/api/v1"
CTX = {"user_name": "Ali", "link": "http://x", "lot_name": "Lot", "lot_address": "Road", "slot_number": "A01", "plate": "LEA1234", "start": "s", "end": "e", "fee": "100",
       "token": "t", "refund": "50", "percent": 80, "minutes": 10, "penalty": "100", "receipt_no": "SP-1", "bd": {"minutes_billed": 60, "base": 100, "peak_surcharge": 0,
       "overstay_penalty": 0, "prepaid": 100, "settlement": 0, "total": 100}, "total": "100", "entry": "e", "exit": "x", "amount_due": 0, "slot_type": "Standard", "total_slots": 1,
       "area": "A"}


@pytest.mark.parametrize("tpl", ["welcome", "booking_confirmed", "booking_cancelled", "expiry_reminder", "overstay_alert", "receipt", "waitlist_available", "password_reset",
                                 "lot_full_admin"])
def test_every_template_renders_branded_html(tpl):
    html = EmailService.render(tpl, {**CTX, "total": 12, "qr_src": None})
    assert "SmartPak" in html and "<table" in html and "{{" not in html


async def test_outbox_fallback_writes_html_file(tmp_path):
    settings.SMTP_USER = ""
    rec = await EmailService.send("driver@test.pk", "Hello", "welcome", {"user_name": "Ali", "link": "http://x"})
    assert rec["status"] == "outbox" and EmailService.mode() == "outbox"
    files = list(Path(settings.OUTBOX_DIR).glob("*driver@test.pk.html"))
    assert len(files) == 1 and "Welcome aboard, Ali" in files[0].read_text(encoding="utf-8")


async def test_smtp_path_embeds_qr_as_cid_and_attaches_pdf(monkeypatch):
    sent = {}
    import aiosmtplib

    async def fake_send(msg, **kw):
        sent["msg"], sent["kw"] = msg, kw
    monkeypatch.setattr(aiosmtplib, "send", fake_send)
    settings.SMTP_USER, settings.SMTP_PASSWORD = "me@gmail.com", "app-pass"
    rec = await EmailService.send("to@test.pk", "Receipt", "booking_confirmed", CTX, attachments=[("r.pdf", b"%PDF-1.4 x", "application/pdf")], qr_png=b"\x89PNG....")
    assert rec["status"] == "sent" and sent["kw"]["hostname"] == settings.SMTP_HOST and sent["kw"]["start_tls"] is True
    names = [p.get_filename() for p in sent["msg"].walk() if p.get_filename()]
    assert "r.pdf" in names and 'src="cid:qrcode"' in rec["html"]


async def test_admin_test_email_endpoint(client):
    admin = await make_user("admin", email="adm@test.pk")
    r = await client.post(f"{API}/admin/test-email", headers=auth(admin))
    assert r.status_code == 200 and r.json() == {"mode": "outbox", "status": "outbox", "to": "adm@test.pk", "error": None}
    ov = (await client.get(f"{API}/admin/email", headers=auth(admin))).json()
    assert ov["mode"] == "outbox"
    assert ov["log"][0]["title"] == "SmartPak test e-mail"  # the test send shows in the admin e-mail table
