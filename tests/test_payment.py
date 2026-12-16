import asyncio

import pytest

from app.core.errors import AppError
from app.models.payment import Payment
from app.models.user import User
from app.services.payment_service import PaymentService
from tests.helpers import auth, book, make_user, setup_driver_lot, window

API = "/api/v1"


async def test_topup_success_updates_wallet_and_records_payment(client):
    d = await make_user(balance=100)
    r = await client.post(f"{API}/wallet/topup", headers=auth(d), json={"amount": 1000, "card_last4": "4242"})
    assert r.status_code == 201 and r.json()["balance"] == 1100
    p = await Payment.find_one({"type": "TOPUP"})
    assert p.status == "SUCCESS" and p.reference.startswith("SIM-")
    assert (await client.get(f"{API}/wallet", headers=auth(d))).json()["balance"] == 1100


async def test_declined_card_0000_fails_without_charging(client):
    d = await make_user(balance=100)
    r = await client.post(f"{API}/wallet/topup", headers=auth(d), json={"amount": 500, "card_last4": "0000"})
    assert r.status_code == 402 and r.json()["error"]["code"] == "PAYMENT_DECLINED"
    assert (await User.get(d.id)).wallet_balance == 100
    assert (await Payment.find_one({"type": "TOPUP"})).status == "FAILED"


@pytest.mark.parametrize("amount", [50, 60000])
async def test_topup_amount_limits(client, amount):
    d = await make_user()
    r = await client.post(f"{API}/wallet/topup", headers=auth(d), json={"amount": amount, "card_last4": "4242"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_AMOUNT"


async def test_topup_validates_card_digits(client):
    d = await make_user()
    r = await client.post(f"{API}/wallet/topup", headers=auth(d), json={"amount": 500, "card_last4": "12ab"})
    assert r.status_code == 422


async def test_wallet_debit_is_atomic_under_concurrency():
    u = await make_user(balance=500)
    results = await asyncio.gather(*[PaymentService.debit_wallet(u.id, 100) for _ in range(8)], return_exceptions=True)
    ok = [r for r in results if not isinstance(r, Exception)]
    failed = [r for r in results if isinstance(r, AppError)]
    assert len(ok) == 5 and len(failed) == 3
    assert (await User.get(u.id)).wallet_balance == 0


async def test_payment_history_and_filter(client):
    d, v, lot, _ = await setup_driver_lot()
    s, e = window(120, 1)
    await client.post(f"{API}/wallet/topup", headers=auth(d), json={"amount": 500, "card_last4": "4242"})
    await book(client, d, lot, v, s, e)
    allp = (await client.get(f"{API}/payments", headers=auth(d))).json()
    topups = (await client.get(f"{API}/payments?type=TOPUP", headers=auth(d))).json()
    assert allp["total"] == 2 and topups["total"] == 1


async def test_driver_cannot_download_someone_elses_receipt(client):
    d, v, lot, _ = await setup_driver_lot()
    other = await make_user()
    s, e = window(120, 1)
    await book(client, d, lot, v, s, e)
    pay = await Payment.find_one({"type": "PREPAID"})
    assert (await client.get(f"{API}/payments/{pay.id}/receipt.pdf", headers=auth(other))).status_code == 404
