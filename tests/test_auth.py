from datetime import timedelta

import jwt

from app.config import settings
from app.core import rate_limit
from app.core import timeutil as tu
from app.core.security import create_token
from app.services.email_service import EmailService
from tests.helpers import auth, make_lot, make_user, make_vehicle

API = "/api/v1"


async def test_register_returns_tokens_and_hides_hash(client):
    r = await client.post(f"{API}/auth/register", json={"name": "Ali Raza", "email": "Ali@Test.pk", "phone": "0300", "password": "Secret123",
                                                         "vehicle": {"plate_number": "lea 1234", "type": "CAR", "make_model": "Civic"}})
    assert r.status_code == 201
    body = r.json()
    assert body["access_token"] and body["refresh_token"]
    assert body["user"]["email"] == "ali@test.pk" and "password_hash" not in body["user"]
    assert body["user"]["role"] == "driver"
    veh = await client.get(f"{API}/vehicles", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert veh.json()[0]["plate_number"] == "LEA1234"


async def test_register_sends_welcome_email(client):
    await client.post(f"{API}/auth/register", json={"name": "Sara", "email": "sara@test.pk", "password": "Secret123"})
    assert any(m["template"] == "welcome" and m["to"] == "sara@test.pk" for m in EmailService.sent)


async def test_register_duplicate_email_conflict(client):
    p = {"name": "Dup", "email": "dup@test.pk", "password": "Secret123"}
    assert (await client.post(f"{API}/auth/register", json=p)).status_code == 201
    r = await client.post(f"{API}/auth/register", json=p)
    assert r.status_code == 409 and r.json()["error"]["code"] == "EMAIL_TAKEN"


async def test_register_weak_password_rejected(client):
    r = await client.post(f"{API}/auth/register", json={"name": "Weak", "email": "w@test.pk", "password": "abcdefgh"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_login_success_and_generic_failure(client):
    await make_user(email="login@test.pk", password="Pass@1234")
    ok = await client.post(f"{API}/auth/login", json={"email": "login@test.pk", "password": "Pass@1234"})
    assert ok.status_code == 200 and ok.json()["user"]["email"] == "login@test.pk"
    bad_pw = await client.post(f"{API}/auth/login", json={"email": "login@test.pk", "password": "nope12345"})
    bad_user = await client.post(f"{API}/auth/login", json={"email": "ghost@test.pk", "password": "nope12345"})
    assert bad_pw.status_code == bad_user.status_code == 401
    assert bad_pw.json()["error"]["message"] == bad_user.json()["error"]["message"]  # no account enumeration


async def test_protected_route_requires_token(client):
    assert (await client.get(f"{API}/auth/me")).status_code == 401
    assert (await client.get(f"{API}/auth/me", headers={"Authorization": "Bearer garbage"})).status_code == 401


async def test_expired_token_rejected(client):
    u = await make_user()
    tok = create_token(str(u.id), "access", timedelta(seconds=-30))
    r = await client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "TOKEN_EXPIRED"


async def test_refresh_token_flow(client):
    await make_user(email="r@test.pk")
    tokens = (await client.post(f"{API}/auth/login", json={"email": "r@test.pk", "password": "Pass@1234"})).json()
    new = await client.post(f"{API}/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert new.status_code == 200 and new.json()["access_token"]
    # an access token must not be usable as a refresh token
    assert (await client.post(f"{API}/auth/refresh", json={"refresh_token": tokens["access_token"]})).status_code == 401


async def test_rbac_driver_cannot_use_admin_or_gate(client):
    d = await make_user("driver")
    assert (await client.get(f"{API}/admin/users", headers=auth(d))).status_code == 403
    assert (await client.get(f"{API}/gate/lot-status", headers=auth(d))).status_code == 403


async def test_rbac_attendant_cannot_book(client):
    lot, _ = await make_lot()
    a = await make_user("attendant", lot=lot)
    r = await client.post(f"{API}/bookings", headers=auth(a), json={"lot_id": str(lot.id), "vehicle_id": "x", "start": "2030-01-01T10:00:00Z", "end": "2030-01-01T12:00:00Z"})
    assert r.status_code == 403


async def test_vehicle_crud_and_unique_plate(client):
    d, other = await make_user(), await make_user()
    h = auth(d)
    r = await client.post(f"{API}/vehicles", headers=h, json={"plate_number": "abc-123", "type": "SUV", "make_model": "Fortuner"})
    assert r.status_code == 201 and r.json()["plate_number"] == "ABC-123"
    dup = await client.post(f"{API}/vehicles", headers=auth(other), json={"plate_number": "ABC-123", "type": "CAR"})
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "PLATE_TAKEN"
    vid = r.json()["id"]
    upd = await client.put(f"{API}/vehicles/{vid}", headers=h, json={"make_model": "Prado"})
    assert upd.json()["make_model"] == "Prado"
    assert (await client.put(f"{API}/vehicles/{vid}", headers=auth(other), json={"make_model": "x"})).status_code == 404  # not yours
    assert (await client.delete(f"{API}/vehicles/{vid}", headers=h)).status_code == 204


async def test_forgot_and_reset_password(client):
    u = await make_user(email="fp@test.pk")
    r = await client.post(f"{API}/auth/forgot-password", json={"email": "fp@test.pk"})
    assert r.status_code == 200
    mail = next(m for m in EmailService.sent if m["template"] == "password_reset")
    token = mail["html"].split("/reset-password/")[1].split('"')[0]
    ok = await client.post(f"{API}/auth/reset-password", json={"token": token, "new_password": "Newpass99"})
    assert ok.status_code == 200
    assert (await client.post(f"{API}/auth/login", json={"email": "fp@test.pk", "password": "Newpass99"})).status_code == 200
    assert (await client.post(f"{API}/auth/reset-password", json={"token": token, "new_password": "Another99"})).status_code == 400  # one-time
    unknown = await client.post(f"{API}/auth/forgot-password", json={"email": "nobody@test.pk"})
    assert unknown.status_code == 200  # same response, no enumeration
    assert "dev_reset_link" not in unknown.json()


async def test_forgot_password_demo_mode_returns_link(client):
    await make_user(email="dm@test.pk")
    body = (await client.post(f"{API}/auth/forgot-password", json={"email": "dm@test.pk"})).json()
    assert "/reset-password/" in body["dev_reset_link"]  # no SMTP configured -> link handed to the UI


async def test_change_password_and_profile(client):
    u = await make_user(email="cp@test.pk")
    h = auth(u)
    assert (await client.post(f"{API}/auth/change-password", headers=h, json={"current_password": "wrong", "new_password": "Newpass99"})).status_code == 400
    assert (await client.post(f"{API}/auth/change-password", headers=h, json={"current_password": "Pass@1234", "new_password": "Newpass99"})).status_code == 200
    upd = await client.put(f"{API}/auth/me", headers=h, json={"name": "New Name"})
    assert upd.json()["name"] == "New Name" and upd.json()["wallet_balance"] == 5000.0  # profile update must not touch wallet


async def test_login_rate_limit(client):
    settings.RATE_LIMIT_ENABLED = True
    rate_limit.reset()
    codes = [(await client.post(f"{API}/auth/login", json={"email": "x@test.pk", "password": "whatever1"})).status_code for _ in range(12)]
    assert codes[:10] == [401] * 10 and codes[10:] == [429, 429]


async def test_forgot_password_never_exposes_link_in_production(client, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "APP_ENV", "production")
    await make_user(email="prod@test.pk")
    body = (await client.post(f"{API}/auth/forgot-password", json={"email": "prod@test.pk"})).json()
    assert "dev_reset_link" not in body


def test_cors_origins_ignore_trailing_slash():
    from app.config import Settings
    assert Settings(CORS_ORIGINS="https://a.example/, http://localhost:5173").cors_list == ["https://a.example", "http://localhost:5173"]
