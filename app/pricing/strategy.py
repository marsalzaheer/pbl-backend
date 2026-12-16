"""Strategy pattern for fee calculation.

``PricingService`` runs a pipeline of strategies over a ``PricingContext``:
BaseRateStrategy -> PeakSurchargeStrategy -> OverstayPenaltyStrategy.
"""
import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.core import timeutil as tu

BLOCK_MIN = 15
MIN_BILLED_MIN = 30


@dataclass
class PricingContext:
    start: datetime
    booked_end: datetime
    exit_time: datetime | None
    base_rate: float
    peak_windows: list[tuple[str, str]]
    peak_multiplier: float
    overstay_penalty_per_hour: float
    grace_minutes: int
    ev_surcharge_per_hour: float = 0.0
    is_ev_slot: bool = False
    discount: float = 0.0
    # outputs --------------------------------------------------------------
    minutes_billed: int = 0
    billed_end: datetime | None = None
    peak_minutes: float = 0.0
    overstay_minutes: int = 0
    base: float = 0.0
    peak_surcharge: float = 0.0
    overstay_penalty: float = 0.0
    ev_surcharge: float = 0.0
    log: list[str] = field(default_factory=list)


def peak_minutes_between(start: datetime, end: datetime, windows: list[tuple[str, str]]) -> float:
    """Minutes of [start, end) (UTC) that fall inside any peak window (windows are Karachi local time)."""
    if end <= start or not windows:
        return 0.0
    ls, le = tu.to_local(start), tu.to_local(end)
    total = 0.0
    day = ls.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    while day <= le:
        for ws, we in windows:
            s, e = tu.parse_hhmm(ws), tu.parse_hhmm(we)
            if s == e:
                continue
            segs = [(s, e)] if s < e else [(s, 1440), (0, e)]  # window crossing midnight
            for a, b in segs:
                w_start, w_end = day + timedelta(minutes=a), day + timedelta(minutes=b)
                overlap = (min(le, w_end) - max(ls, w_start)).total_seconds() / 60
                if overlap > 0:
                    total += overlap
        day += timedelta(days=1)
    return total


class PricingStrategy(ABC):
    @abstractmethod
    def apply(self, ctx: PricingContext) -> None: ...


class BaseRateStrategy(PricingStrategy):
    """15-minute blocks rounded up, minimum 30 minutes, optional EV surcharge.

    Estimates bill the booked window. At check-out the actual exit is billed, so an early exit is refunded
    the unused time (Phase 2 check-out use case 3a, Phase 3 TC-25 / PR-8) and an overstay pays the extra time.
    """

    def apply(self, ctx: PricingContext) -> None:
        raw_end = ctx.exit_time or ctx.booked_end
        raw_min = max((raw_end - ctx.start).total_seconds() / 60, 0)
        blocks = max(math.ceil(raw_min / BLOCK_MIN - 1e-9), MIN_BILLED_MIN // BLOCK_MIN)
        ctx.minutes_billed = blocks * BLOCK_MIN
        ctx.billed_end = ctx.start + timedelta(minutes=ctx.minutes_billed)
        ctx.base = blocks * (ctx.base_rate / 4)
        if ctx.is_ev_slot and ctx.ev_surcharge_per_hour:
            ctx.ev_surcharge = ctx.minutes_billed / 60 * ctx.ev_surcharge_per_hour
        ctx.log.append(f"{blocks} x 15-min blocks @ {ctx.base_rate / 4:.2f}")


class PeakSurchargeStrategy(PricingStrategy):
    def apply(self, ctx: PricingContext) -> None:
        ctx.peak_minutes = peak_minutes_between(ctx.start, ctx.billed_end, ctx.peak_windows)
        ctx.peak_surcharge = ctx.peak_minutes / 60 * ctx.base_rate * (ctx.peak_multiplier - 1)
        if ctx.peak_minutes:
            ctx.log.append(f"{ctx.peak_minutes:.0f} peak minutes x{ctx.peak_multiplier}")


class OverstayPenaltyStrategy(PricingStrategy):
    """Penalty per started hour once the grace period after the booked end is exceeded."""

    def apply(self, ctx: PricingContext) -> None:
        if ctx.exit_time is None:
            return
        over = (ctx.exit_time - ctx.booked_end).total_seconds() / 60 - ctx.grace_minutes
        ctx.overstay_minutes = max(0, math.ceil(over - 1e-9)) if over > 0 else 0
        ctx.overstay_penalty = math.ceil(ctx.overstay_minutes / 60) * ctx.overstay_penalty_per_hour
        if ctx.overstay_minutes:
            ctx.log.append(f"overstay {ctx.overstay_minutes} min after grace")
