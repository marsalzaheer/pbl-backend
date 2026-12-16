# SmartPak – Backend Test Report

- **Command:** `cd backend; .\.venv\Scripts\python -m pytest --cov=app --cov-report=term -q`
- **Date:** 2026-12-10 (re-run after Phase 3 acceptance fixes)
- **Environment:** Python 3.14.4 (originally 3.11.9), Windows 11, mongomock-motor (no MongoDB needed), frozen clock fixture for time-dependent rules
- **Result:** **170 passed, 0 failed** (33 s)
- **Coverage:** **85 %** of 3 188 statements (`seed.py` is a CLI script and is exercised manually; excluding it coverage is ~92 %)

## Results by module

| Test file | Tests | Covers |
|---|---:|---|
| test_auth.py | 14 | F1 register/login/refresh/logout, roles, password reset, rate limit, vehicles |
| test_lots.py | 11 | F2 search, filters, nearby sort, availability, favourites, reviews |
| test_booking.py | 14 | F3 reserve/cancel/extend, validation, refund rules (100 % / 80 %), no-show |
| test_conflicts.py | 15 | overlap detection, boundaries, two simultaneous bookings (race) |
| test_pricing.py | 11 | F4 base/peak/overstay strategies, 15-min blocks, worked example 300 / 475 / +175 |
| test_payment.py | 8 | wallet top-up, atomic debit, declined card (…0000), pending cash settlement |
| test_gate.py | 12 | F5 QR check-in/out, early/late, overstay, plate scan, staff role |
| test_admin.py | 10 | admin lots/slots/pricing CRUD, users, analytics, CSV export |
| test_email.py | 12 | E1 templates, outbox fallback, SMTP failure isolation |
| test_notifications.py | 7 | in-app channel, read/unread, observer fan-out |
| test_scheduler.py | 5 | expiry reminders, overstay alerts, no-show sweep |
| test_waitlist.py | 4 | E4 join, notify on cancellation |
| test_phase3_acceptance.py | 46 | Phase 3 report §7.2 TC-01…TC-37 and §4.4 PR-1…PR-8, one test per case |
| **Total** | **170** | |

## Lowest-coverage modules
`seed.py` 0 % (script), `database.py` 43 % (real-Mongo branch), `logging.py` 50 %, `realtime.py` 69 % (socket handlers), `main.py` 69 %, `scheduler.py` 77 %.

## Frontend (vitest)
`cd frontend; npx vitest run` → **15 passed** (price formatting, PKT conversion, validators, booking form validation, pricing simulator worked example 300/475, route guards).

## Phase 3 acceptance run (2026-12-10)
All 37 test cases and 8 pricing rules from the Phase 3 report pass. Two cases failed before fixes:
- **TC-20** tampered QR returned 400; the report specifies 422 "invalid ticket". `QRService.parse` now raises 422 `INVALID_QR` with an "Invalid ticket: ..." message.
- **TC-25 / PR-8** early exit billed the full booked time. Check-out now bills the actual stay (minimum 30 min) and refunds the difference to the wallet, as in Phase 2 use case "3a. Exit before the booked end -> partial refund". Walk-ins keep paying their cash hours. The frontend fee simulator mirrors the rule.
- **Slot assignment** (found during the run): a booking starting more than 30 min ahead could be given the slot of an overstaying car. `ConflictChecker.pick_slot` now prefers empty slots, then slots whose car is due out on time, and uses an overstaying car's slot only as a last resort (3 regression tests in test_conflicts.py).
- **Availability vs. booking engine** (found while capturing report screenshots): `GET /lots/{id}/availability` counted a bay with a parked (overstaying) car as free for a stay starting within 30 min, while `pick_slot` refuses it, so the lot page could show "1 free" and then answer 409. Availability now applies the same rule (`test_availability_matches_pick_slot_for_occupied_bays`).
