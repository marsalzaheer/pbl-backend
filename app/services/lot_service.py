"""Search, availability, slot status maintenance, favourites and reviews."""
import math
from datetime import timedelta

from app.core import timeutil as tu
from app.core.errors import bad_request, conflict, forbidden, not_found
from app.models.enums import ACTIVE_STATUSES, BookingStatus, SlotStatus
from app.models.favorite import Favorite
from app.models.parking_slot import ParkingSlot
from app.models.review import Review
from app.notifications.channels import EmailPayload
from app.models.enums import NotificationType
from app.repositories.booking_repo import BookingRepository
from app.repositories.lot_repo import LotRepository, PricingRuleRepository, SlotRepository
from app.repositories.misc_repo import FavoriteRepository, ReviewRepository, WaitlistRepository
from app.services.pricing_service import PricingService
from app.services.realtime import RealtimeService

RESERVE_LEAD = timedelta(minutes=30)


def haversine(lat1, lng1, lat2, lng2) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _v(x):
    return getattr(x, "value", x)


class LotService:
    # ------------------------------------------------------------------ counts
    @staticmethod
    def count_slots(slots) -> dict:
        c = {"total": 0, "free": 0, "reserved": 0, "occupied": 0, "maintenance": 0}
        for s in slots:
            c["total"] += 1
            c[_v(s.status).lower()] += 1
        return c

    @classmethod
    async def counts_by_lot(cls) -> dict:
        grouped: dict = {}
        for s in await SlotRepository.all():
            grouped.setdefault(s.lot_id, []).append(s)
        return {lid: cls.count_slots(sl) for lid, sl in grouped.items()}, {lid: sorted({_v(s.slot_type) for s in sl}) for lid, sl in grouped.items()}

    # ------------------------------------------------------------------ cards
    @classmethod
    def card(cls, lot, counts: dict, types: list, rule, is_fav: bool = False, distance: float | None = None) -> dict:
        rate, is_peak = PricingService.current_rate(rule) if rule else (0, False)
        return {
            "id": str(lot.id), "name": lot.name, "address": lot.address, "area": lot.area, "lat": lot.lat, "lng": lot.lng,
            "has_cover": lot.has_cover, "has_ev": lot.has_ev, "rating_avg": lot.rating_avg, "rating_count": lot.rating_count,
            "is_active": lot.is_active, "image_url": lot.image_url, "opening_hours": lot.opening_hours, "description": lot.description,
            **counts, "slot_types": types,
            "base_rate": rule.base_rate_per_hour if rule else 0, "current_rate": rate, "is_peak": is_peak,
            "distance_km": round(distance, 2) if distance is not None else None, "is_favorite": is_fav,
        }

    @classmethod
    async def search(cls, user, q=None, area=None, min_price=None, max_price=None, covered=None, ev=None, slot_type=None,
                     lat=None, lng=None, radius_km=None, sort="distance", only_available=False, favorites_only=False,
                     page=1, page_size=50):
        lots = await LotRepository.all(active_only=True)
        counts, types = await cls.counts_by_lot()
        rules = {r.lot_id: r for r in await _all_rules()}
        favs = {f.lot_id for f in await FavoriteRepository.for_driver(user.id)} if _v(user.role) == "driver" else set()
        out = []
        for lot in lots:
            c = counts.get(lot.id, {"total": 0, "free": 0, "reserved": 0, "occupied": 0, "maintenance": 0})
            rule = rules.get(lot.id)
            if q and q.lower() not in f"{lot.name} {lot.address} {lot.area}".lower():
                continue
            if area and area.lower() != lot.area.lower():
                continue
            if covered and not lot.has_cover:
                continue
            if ev and not lot.has_ev:
                continue
            if slot_type and slot_type not in types.get(lot.id, []):
                continue
            price = rule.base_rate_per_hour if rule else 0
            if min_price is not None and price < min_price:
                continue
            if max_price is not None and price > max_price:
                continue
            if only_available and c["free"] <= 0:
                continue
            if favorites_only and lot.id not in favs:
                continue
            dist = haversine(lat, lng, lot.lat, lot.lng) if lat is not None and lng is not None else None
            if radius_km is not None and dist is not None and dist > radius_km:
                continue
            out.append(cls.card(lot, c, types.get(lot.id, []), rule, lot.id in favs, dist))
        keyf = {"price": lambda x: x["base_rate"], "rating": lambda x: -x["rating_avg"],
                "availability": lambda x: -x["free"], "distance": lambda x: (x["distance_km"] is None, x["distance_km"] or 0, x["name"])}
        out.sort(key=keyf.get(sort, keyf["distance"]))
        total = len(out)
        start = (page - 1) * page_size
        return out[start:start + page_size], total

    @classmethod
    async def detail(cls, user, lot_id) -> dict:
        lot = await cls._lot(lot_id)
        slots = await SlotRepository.by_lot(lot.id)
        rule = await PricingService.get_rule(lot.id)
        fav = bool(await FavoriteRepository.get(user.id, lot.id)) if _v(user.role) == "driver" else False
        c = cls.count_slots(slots)
        card = cls.card(lot, c, sorted({_v(s.slot_type) for s in slots}), rule, fav)
        card["pricing"] = {"base_rate_per_hour": rule.base_rate_per_hour, "peak_multiplier": rule.peak_multiplier,
                           "peak_windows": [w.model_dump() for w in rule.peak_windows],
                           "overstay_penalty_per_hour": rule.overstay_penalty_per_hour, "grace_minutes": rule.grace_minutes,
                           "ev_surcharge_per_hour": rule.ev_surcharge_per_hour}
        card["type_counts"] = {t: sum(1 for s in slots if _v(s.slot_type) == t) for t in {_v(s.slot_type) for s in slots}}
        card["on_waitlist"] = bool(await WaitlistRepository.get(lot.id, user.id)) if _v(user.role) == "driver" else False
        return card

    @classmethod
    async def _lot(cls, lot_id):
        lot = await LotRepository.get(lot_id)
        if lot is None:
            raise not_found("Parking lot not found", "LOT_NOT_FOUND")
        return lot

    @classmethod
    async def slots(cls, lot_id) -> list[dict]:
        lot = await cls._lot(lot_id)
        return [{"id": str(s.id), "slot_number": s.slot_number, "slot_type": _v(s.slot_type), "status": _v(s.status)}
                for s in await SlotRepository.by_lot(lot.id)]

    @classmethod
    async def availability(cls, lot_id, start, end, slot_type=None) -> dict:
        lot = await cls._lot(lot_id)
        if end <= start:
            raise bad_request("INVALID_TIME", "End time must be after start time")
        slots = await SlotRepository.by_lot(lot.id, slot_type)
        busy = {b.slot_id for b in await BookingRepository.conflicts_in_lot(lot.id, start, end)}
        # Same rule as ConflictChecker.pick_slot: a stay starting within 30 min cannot use a bay that still has a car in it.
        immediate = start <= tu.utcnow() + timedelta(minutes=30)
        rows, per_type = [], {}
        for s in slots:
            ok = s.id not in busy and _v(s.status) != SlotStatus.MAINTENANCE.value                 and not (immediate and _v(s.status) == SlotStatus.OCCUPIED.value)
            rows.append({"id": str(s.id), "slot_number": s.slot_number, "slot_type": _v(s.slot_type), "status": _v(s.status), "available": ok})
            per_type[_v(s.slot_type)] = per_type.get(_v(s.slot_type), 0) + (1 if ok else 0)
        return {"lot_id": str(lot.id), "start": start, "end": end, "slots": rows, "available_by_type": per_type,
                "available_total": sum(per_type.values())}

    # ------------------------------------------------------------------ slot status machine
    @staticmethod
    def compute_status(slot, bookings, now) -> str:
        if _v(slot.status) == SlotStatus.MAINTENANCE.value:
            return SlotStatus.MAINTENANCE.value
        new = SlotStatus.FREE.value
        for b in bookings:
            if _v(b.status) == BookingStatus.CHECKED_IN.value:
                return SlotStatus.OCCUPIED.value
            if _v(b.status) == BookingStatus.CONFIRMED.value and b.start_time <= now + RESERVE_LEAD and b.end_time > now:
                new = SlotStatus.RESERVED.value
        return new

    @classmethod
    async def refresh_slot(cls, slot: ParkingSlot, emit: bool = True) -> str:
        """Recompute FREE/RESERVED/OCCUPIED from bookings (idempotent). Emits realtime + lot-full alert on change."""
        bookings = await BookingRepository.active_for_slot(slot.id)
        new = cls.compute_status(slot, bookings, tu.utcnow())
        old = _v(slot.status)
        if new != old:
            slot.status = SlotStatus(new)
            await slot.save()
            if emit:
                await RealtimeService.slot_update(slot.lot_id, slot.id, new)
                await RealtimeService.lot_update(slot.lot_id)
                if new in (SlotStatus.RESERVED.value, SlotStatus.OCCUPIED.value):
                    await cls.check_lot_full(slot.lot_id)
        return new

    @classmethod
    async def refresh_slot_by_id(cls, slot_id) -> str | None:
        slot = await SlotRepository.get(slot_id)
        return await cls.refresh_slot(slot) if slot else None

    @classmethod
    async def check_lot_full(cls, lot_id) -> bool:
        from app.services.notification_service import NotificationService
        slots = [s for s in await SlotRepository.by_lot(lot_id) if _v(s.status) != SlotStatus.MAINTENANCE.value]
        if not slots or any(_v(s.status) == SlotStatus.FREE.value for s in slots):
            return False
        lot = await LotRepository.get(lot_id)
        now = tu.utcnow()
        if lot.last_full_alert_at and now - lot.last_full_alert_at < timedelta(minutes=30):
            return True
        lot.last_full_alert_at = now
        await lot.save()
        await NotificationService.notify_admins(
            NotificationType.LOT_FULL, f"{lot.name} is full", f"All {len(slots)} slots at {lot.name} are reserved or occupied.",
            {"lot_id": str(lot.id)}, EmailPayload("lot_full_admin", f"Lot full: {lot.name}", {"lot_name": lot.name, "total": len(slots), "area": lot.area}))
        return True

    @classmethod
    async def public_stats(cls) -> dict:
        from app.repositories.user_repo import UserRepository
        slots = await SlotRepository.all()
        c = cls.count_slots(slots)
        return {"lots": len(await LotRepository.all()), "total_slots": c["total"], "free_slots": c["free"],
                "drivers": await UserRepository.count({"role": "driver"}),
                "completed_bookings": await BookingRepository.count({"status": BookingStatus.COMPLETED.value})}

    # ------------------------------------------------------------------ favourites & reviews (E2)
    @classmethod
    async def toggle_favorite(cls, user, lot_id) -> dict:
        lot = await cls._lot(lot_id)
        fav = await FavoriteRepository.get(user.id, lot.id)
        if fav:
            await fav.delete()
            return {"is_favorite": False}
        await Favorite(driver_id=user.id, lot_id=lot.id).insert()
        return {"is_favorite": True}

    @classmethod
    async def reviews(cls, lot_id) -> list:
        lot = await cls._lot(lot_id)
        return await ReviewRepository.for_lot(lot.id)

    @classmethod
    async def add_review(cls, user, lot_id, rating: int, comment: str) -> Review:
        lot = await cls._lot(lot_id)
        done = await BookingRepository.count({"driver_id": user.id, "lot_id": lot.id, "status": BookingStatus.COMPLETED.value})
        if not done:
            raise forbidden("You can only review a lot after completing a booking there", "REVIEW_NOT_ALLOWED")
        if await ReviewRepository.get(lot.id, user.id):
            raise conflict("ALREADY_REVIEWED", "You have already reviewed this lot")
        review = Review(lot_id=lot.id, driver_id=user.id, driver_name=user.name, rating=rating, comment=comment.strip())
        await review.insert()
        await cls.recompute_rating(lot)
        return review

    @staticmethod
    async def recompute_rating(lot) -> None:
        rows = await ReviewRepository.for_lot(lot.id)
        lot.rating_count = len(rows)
        lot.rating_avg = round(sum(r.rating for r in rows) / len(rows), 2) if rows else 0.0
        await lot.save()

    @classmethod
    async def favorites(cls, user) -> list[dict]:
        ids = {f.lot_id for f in await FavoriteRepository.for_driver(user.id)}
        cards, _ = await cls.search(user, favorites_only=True, page_size=100)
        return [c for c in cards if c["id"] in {str(i) for i in ids}]


async def _all_rules():
    from app.models.pricing_rule import PricingRule
    return await PricingRule.find({}).to_list()
