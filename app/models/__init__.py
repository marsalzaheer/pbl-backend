from app.models.booking import Booking
from app.models.favorite import Favorite
from app.models.notification import Notification
from app.models.parking_lot import ParkingLot
from app.models.parking_slot import ParkingSlot
from app.models.payment import Payment
from app.models.pricing_rule import PricingRule
from app.models.receipt import Receipt
from app.models.review import Review
from app.models.user import User
from app.models.vehicle import Vehicle
from app.models.waitlist import WaitlistEntry

ALL_MODELS = [User, Vehicle, ParkingLot, ParkingSlot, PricingRule, Booking, Payment, Receipt,
              Notification, Review, Favorite, WaitlistEntry]
