"""Admin analytics + CSV export. Aggregation is done in Python over range-filtered queries (fast for campus-scale data)."""
import csv
import io
from collections import defaultdict
from datetime import date, datetime, timedelta

from app.core import timeutil as tu
from app.core.errors import bad_request
from app.models.payment import Payment
from app.repositories.booking_repo import BookingRepository
from app.repositories.lot_repo import LotRepository, SlotRepository
from app.repositories.user_repo import UserRepository
from app.services.lot_service import LotService


def _v(x):
    return getattr(x, "value", x)


def parse_range(date_from: str | None, date_to: str | None) -> tuple[datetime, datetime]:
    """'YYYY-MM-DD' (Karachi local days, inclusive) -> naive UTC [start, end)."""
    try:
        today = tu.to_local(tu.utcnow()).date()
        d_to = date.fromisoformat(date_to) if date_to else today
        d_from = date.fromisoformat(date_from) if date_from else d_to - timedelta(days=29)
    except ValueError:
        raise bad_request("INVALID_DATE", "Dates must be formatted YYYY-MM-DD")
    if d_from > d_to:
        raise bad_request("INVALID_DATE", "'from' must not be after 'to'")
    start = tu.from_local(datetime(d_from.year, d_from.month, d_from.day))
    end = tu.from_local(datetime(d_to.year, d_to.month, d_to.day)) + timedelta(days=1)
    return start, end


def _local_day(dt: datetime) -> str:
    return tu.to_local(dt).date().isoformat()


class AnalyticsService:
    @staticmethod
    async def _closed(start, end):
        return await BookingRepository.find({"closed_at": {"$gte": start, "$lt": end}, "final_fee": {"$ne": None}}, sort="closed_at")

    @classmethod
    async def revenue(cls, date_from=None, date_to=None) -> dict:
        s, e = parse_range(date_from, date_to)
        by_day: dict = defaultdict(lambda: {"revenue": 0.0, "bookings": 0})
        d = s
        while d < e:
            by_day[_local_day(d)]
            d += timedelta(days=1)
        for b in await cls._closed(s, e):
            row = by_day[_local_day(b.closed_at)]
            row["revenue"] += b.final_fee or 0
            row["bookings"] += 1
        series = [{"date": k, "revenue": round(v["revenue"], 2), "bookings": v["bookings"]} for k, v in sorted(by_day.items())]
        return {"series": series, "total": round(sum(x["revenue"] for x in series), 2)}

    @classmethod
    async def peak_hours(cls, date_from=None, date_to=None) -> dict:
        s, e = parse_range(date_from, date_to)
        rows = await BookingRepository.find({"start_time": {"$gte": s, "$lt": e}})
        hours = [0] * 24
        heat: dict = defaultdict(int)
        for b in rows:
            loc = tu.to_local(b.start_time)
            hours[loc.hour] += 1
            heat[(loc.weekday(), loc.hour)] += 1
        return {"hours": [{"hour": h, "label": f"{h:02d}:00", "bookings": c} for h, c in enumerate(hours)],
                "heatmap": [{"weekday": w, "hour": h, "count": c} for (w, h), c in sorted(heat.items())],
                "busiest_hour": max(range(24), key=lambda h: hours[h]) if any(hours) else None}

    @classmethod
    async def occupancy(cls, date_from=None, date_to=None) -> dict:
        s, e = parse_range(date_from, date_to)
        lots = await LotRepository.all(active_only=False)
        slots_by_lot: dict = defaultdict(list)
        for sl in await SlotRepository.all():
            slots_by_lot[sl.lot_id].append(sl)
        booked_min: dict = defaultdict(float)
        for b in await BookingRepository.find({"start_time": {"$gte": s, "$lt": e}, "status": {"$in": ["COMPLETED", "CHECKED_IN"]}}):
            end_t = b.exit_time or b.end_time
            booked_min[b.lot_id] += max(0, (end_t - (b.entry_time or b.start_time)).total_seconds() / 60)
        range_min = (e - s).total_seconds() / 60
        out = []
        for lot in lots:
            c = LotService.count_slots(slots_by_lot.get(lot.id, []))
            usable = max(c["total"] - c["maintenance"], 1)
            out.append({"lot_id": str(lot.id), "name": lot.name, **c, "occupancy_pct": round((c["reserved"] + c["occupied"]) / usable * 100, 1),
                        "utilisation_pct": round(min(100.0, booked_min[lot.id] / (usable * range_min) * 100), 1)})
        return {"lots": out}

    @classmethod
    async def top_lots(cls, date_from=None, date_to=None, limit: int = 5) -> dict:
        s, e = parse_range(date_from, date_to)
        lots = {l.id: l for l in await LotRepository.all(active_only=False)}
        agg: dict = defaultdict(lambda: {"revenue": 0.0, "bookings": 0})
        for b in await cls._closed(s, e):
            agg[b.lot_id]["revenue"] += b.final_fee or 0
            agg[b.lot_id]["bookings"] += 1
        rows = [{"lot_id": str(k), "name": lots[k].name if k in lots else "?", "revenue": round(v["revenue"], 2), "bookings": v["bookings"],
                 "rating": lots[k].rating_avg if k in lots else 0} for k, v in agg.items()]
        rows.sort(key=lambda r: r["revenue"], reverse=True)
        return {"lots": rows[:limit]}

    @classmethod
    async def overview(cls, date_from=None, date_to=None) -> dict:
        s, e = parse_range(date_from, date_to)
        rev = await cls.revenue(date_from, date_to)
        today_s = tu.from_local(tu.to_local(tu.utcnow()).replace(hour=0, minute=0, second=0, microsecond=0))
        today_rev = sum(b.final_fee or 0 for b in await cls._closed(today_s, today_s + timedelta(days=1)))
        slots = await SlotRepository.all()
        c = LotService.count_slots(slots)
        usable = max(c["total"] - c["maintenance"], 1)
        status_counts: dict = defaultdict(int)
        for b in await BookingRepository.find({"start_time": {"$gte": s, "$lt": e}}):
            status_counts[_v(b.status)] += 1
        return {
            "total_revenue": rev["total"], "today_revenue": round(today_rev, 2), "occupancy_pct": round((c["reserved"] + c["occupied"]) / usable * 100, 1),
            "active_bookings": await BookingRepository.count({"status": {"$in": ["CONFIRMED", "CHECKED_IN"]}}),
            "users_total": await UserRepository.count(), "drivers_total": await UserRepository.count({"role": "driver"}),
            "lots_total": len(await LotRepository.all(active_only=False)), "slots": c,
            "bookings_by_status": [{"status": k, "count": v} for k, v in sorted(status_counts.items())],
            "bookings_in_range": sum(status_counts.values()), "daily_revenue": rev["series"],
            "range": {"from": _local_day(s), "to": _local_day(e - timedelta(seconds=1))},
        }

    # ------------------------------------------------------------------ CSV (E3)
    @classmethod
    async def export_csv(cls, kind: str, date_from=None, date_to=None) -> str:
        buf = io.StringIO()
        w = csv.writer(buf)
        s, e = parse_range(date_from, date_to)
        if kind == "revenue":
            lots = {l.id: l.name for l in await LotRepository.all(active_only=False)}
            agg: dict = defaultdict(lambda: [0, 0.0])
            for b in await cls._closed(s, e):
                k = (_local_day(b.closed_at), lots.get(b.lot_id, "?"))
                agg[k][0] += 1
                agg[k][1] += b.final_fee or 0
            w.writerow(["date", "lot", "bookings", "revenue_pkr"])
            for (day, lot), (n, r) in sorted(agg.items()):
                w.writerow([day, lot, n, f"{r:.2f}"])
        elif kind == "occupancy":
            data = await cls.occupancy(date_from, date_to)
            w.writerow(["lot", "total_slots", "free", "reserved", "occupied", "maintenance", "occupancy_pct", "utilisation_pct"])
            for r in data["lots"]:
                w.writerow([r["name"], r["total"], r["free"], r["reserved"], r["occupied"], r["maintenance"], r["occupancy_pct"], r["utilisation_pct"]])
        elif kind == "bookings":
            lots = {l.id: l.name for l in await LotRepository.all(active_only=False)}
            w.writerow(["booking_id", "lot", "plate", "status", "start_pkt", "end_pkt", "entry_pkt", "exit_pkt", "estimated_fee", "final_fee", "walk_in"])
            for b in await BookingRepository.find({"start_time": {"$gte": s, "$lt": e}}, sort="start_time"):
                w.writerow([str(b.id), lots.get(b.lot_id, "?"), b.plate_number, _v(b.status), tu.fmt_local(b.start_time, "%Y-%m-%d %H:%M"),
                            tu.fmt_local(b.end_time, "%Y-%m-%d %H:%M"), tu.fmt_local(b.entry_time, "%Y-%m-%d %H:%M") if b.entry_time else "",
                            tu.fmt_local(b.exit_time, "%Y-%m-%d %H:%M") if b.exit_time else "", b.estimated_fee, b.final_fee if b.final_fee is not None else "",
                            b.is_walk_in])
        else:
            raise bad_request("INVALID_REPORT", "type must be revenue, occupancy or bookings")
        return buf.getvalue()

    @staticmethod
    async def payments_page(page: int, size: int, ptype: str | None = None, status: str | None = None):
        q: dict = {}
        if ptype:
            q["type"] = ptype
        if status:
            q["status"] = status
        cur = Payment.find(q)
        total = await cur.count()
        return await cur.sort("-created_at").skip((page - 1) * size).limit(size).to_list(), total
