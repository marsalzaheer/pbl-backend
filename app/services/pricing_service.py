"""Composes the pricing strategies (Strategy pattern) and exposes estimate / final-fee helpers."""
from datetime import datetime

from beanie import PydanticObjectId

from app.core import timeutil as tu
from app.core.errors import not_found
from app.models.enums import SlotType
from app.models.pricing_rule import PricingRule
from app.pricing.strategy import (BaseRateStrategy, OverstayPenaltyStrategy, PeakSurchargeStrategy,
                                  PricingContext, peak_minutes_between)
from app.repositories.lot_repo import LotRepository, PricingRuleRepository

PIPELINE = [BaseRateStrategy(), PeakSurchargeStrategy(), OverstayPenaltyStrategy()]


def money(x: float) -> float:
    return round(x + 1e-9, 2)


class PricingService:
    @staticmethod
    async def get_rule(lot_id) -> PricingRule:
        lot_id = PydanticObjectId(str(lot_id))
        rule = await PricingRuleRepository.by_lot(lot_id)
        if rule is None:
            rule = PricingRule(lot_id=lot_id)
        return rule

    @staticmethod
    def compute(rule: PricingRule, start: datetime, booked_end: datetime, slot_type, exit_time: datetime | None = None,
                discount: float = 0.0) -> dict:
        st = getattr(slot_type, "value", slot_type)
        ctx = PricingContext(
            start=start, booked_end=booked_end, exit_time=exit_time, base_rate=rule.base_rate_per_hour,
            peak_windows=[(w.start, w.end) for w in rule.peak_windows], peak_multiplier=rule.peak_multiplier,
            overstay_penalty_per_hour=rule.overstay_penalty_per_hour, grace_minutes=rule.grace_minutes,
            ev_surcharge_per_hour=rule.ev_surcharge_per_hour, is_ev_slot=(st == SlotType.EV_CHARGING.value), discount=discount,
        )
        for strategy in PIPELINE:
            strategy.apply(ctx)
        total = ctx.base + ctx.peak_surcharge + ctx.overstay_penalty + ctx.ev_surcharge - ctx.discount
        return {
            "base": money(ctx.base), "peak_surcharge": money(ctx.peak_surcharge),
            "overstay_penalty": money(ctx.overstay_penalty), "ev_surcharge": money(ctx.ev_surcharge),
            "discount": money(ctx.discount), "total": money(total), "minutes_billed": ctx.minutes_billed,
            "peak_minutes": round(ctx.peak_minutes, 1), "overstay_minutes": ctx.overstay_minutes,
            "rate_per_hour": rule.base_rate_per_hour, "currency": "PKR",
        }

    @classmethod
    async def estimate(cls, lot_id, slot_type, start: datetime, end: datetime) -> dict:
        if await LotRepository.get(lot_id) is None:
            raise not_found("Parking lot not found", "LOT_NOT_FOUND")
        rule = await cls.get_rule(lot_id)
        return cls.compute(rule, start, end, slot_type)

    @staticmethod
    def current_rate(rule: PricingRule, at: datetime | None = None) -> tuple[float, bool]:
        at = at or tu.utcnow()
        windows = [(w.start, w.end) for w in rule.peak_windows]
        from datetime import timedelta
        is_peak = peak_minutes_between(at, at + timedelta(minutes=1), windows) > 0
        rate = rule.base_rate_per_hour * (rule.peak_multiplier if is_peak else 1)
        return round(rate, 2), is_peak
