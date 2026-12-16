"""Pricing rules (F4). Times are UTC; Karachi = UTC+5, so 17:00 PKT = 12:00 UTC."""
from datetime import datetime, timedelta

import pytest

from app.models.pricing_rule import PeakWindow, PricingRule
from app.pricing.strategy import peak_minutes_between
from app.services.pricing_service import PricingService
from tests.helpers import auth, iso, make_lot, make_user, window

API = "/api/v1"
PEAKS = [PeakWindow(start="08:00", end="11:00"), PeakWindow(start="17:00", end="20:00")]


def rule(**kw):
    base = dict(lot_id="0" * 24, base_rate_per_hour=100, peak_windows=PEAKS, peak_multiplier=1.5, overstay_penalty_per_hour=100, grace_minutes=10)
    base.update(kw)
    return PricingRule.model_construct(**base)


def utc(h, m=0, day=10):  # build a UTC instant for a given PKT hour
    return datetime(2026, 12, day, h, m) - timedelta(hours=5)


def test_worked_example_estimate_300():
    bd = PricingService.compute(rule(), utc(17), utc(19), "STANDARD")
    assert bd["base"] == 200 and bd["peak_surcharge"] == 100 and bd["total"] == 300


def test_worked_example_final_475_settlement_plus_175():
    r = rule()
    estimate = PricingService.compute(r, utc(17), utc(19), "STANDARD")["total"]
    final = PricingService.compute(r, utc(17), utc(19), "STANDARD", exit_time=utc(19, 30))
    assert final["minutes_billed"] == 150 and final["base"] == 250 and final["peak_surcharge"] == 125
    assert final["overstay_minutes"] == 20 and final["overstay_penalty"] == 100
    assert final["total"] == 475
    assert final["total"] - estimate == 175


def test_minimum_billed_is_30_minutes():
    bd = PricingService.compute(rule(peak_windows=[]), utc(13), utc(13, 10), "STANDARD")
    assert bd["minutes_billed"] == 30 and bd["total"] == 50


def test_billing_rounds_up_to_15_minute_blocks():
    bd = PricingService.compute(rule(peak_windows=[]), utc(13), utc(14, 1), "STANDARD")  # 61 min -> 75 min
    assert bd["minutes_billed"] == 75 and bd["total"] == 125


def test_partial_peak_overlap_only_surcharges_peak_minutes():
    bd = PricingService.compute(rule(), utc(16), utc(18), "STANDARD")  # 1h normal + 1h in 17:00-20:00 peak
    assert bd["peak_minutes"] == 60 and bd["peak_surcharge"] == 50 and bd["total"] == 250


def test_peak_window_crossing_midnight():
    assert peak_minutes_between(utc(23), utc(23) + timedelta(hours=3), [("22:00", "02:00")]) == 180


def test_exit_within_grace_has_no_penalty():
    bd = PricingService.compute(rule(peak_windows=[]), utc(13), utc(15), "STANDARD", exit_time=utc(15, 10))
    assert bd["overstay_penalty"] == 0 and bd["overstay_minutes"] == 0


def test_overstay_penalty_per_started_hour():
    bd = PricingService.compute(rule(peak_windows=[]), utc(13), utc(15), "STANDARD", exit_time=utc(17, 15))  # 135 min over, 125 after grace -> 3 h
    assert bd["overstay_penalty"] == 300


def test_early_exit_bills_actual_time_with_30_min_minimum():
    bd = PricingService.compute(rule(peak_windows=[]), utc(13), utc(15), "STANDARD", exit_time=utc(14))
    assert bd["total"] == 100
    bd = PricingService.compute(rule(peak_windows=[]), utc(13), utc(15), "STANDARD", exit_time=utc(13, 10))
    assert bd["minutes_billed"] == 30 and bd["total"] == 50


def test_ev_surcharge_applies_to_ev_slots_only():
    r = rule(peak_windows=[], ev_surcharge_per_hour=40)
    assert PricingService.compute(r, utc(13), utc(15), "EV_CHARGING")["ev_surcharge"] == 80
    assert PricingService.compute(r, utc(13), utc(15), "STANDARD")["ev_surcharge"] == 0


async def test_estimate_endpoint_matches_service(client):
    lot, _ = await make_lot(rate=100, windows=[{"start": "00:00", "end": "23:59"}])
    d = await make_user()
    s, e = window(60, 2)
    r = await client.post(f"{API}/pricing/estimate", headers=auth(d), json={"lot_id": str(lot.id), "slot_type": "STANDARD", "start": iso(s), "end": iso(e)})
    assert r.status_code == 200
    body = r.json()
    assert body["minutes_billed"] == 120 and body["base"] == 200 and body["total"] > 200
