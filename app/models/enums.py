from enum import Enum


class Role(str, Enum):
    driver = "driver"
    attendant = "attendant"
    admin = "admin"


class VehicleType(str, Enum):
    CAR = "CAR"
    BIKE = "BIKE"
    SUV = "SUV"
    EV = "EV"


class SlotType(str, Enum):
    STANDARD = "STANDARD"
    EV_CHARGING = "EV_CHARGING"
    DISABLED = "DISABLED"
    COVERED = "COVERED"


class SlotStatus(str, Enum):
    FREE = "FREE"
    RESERVED = "RESERVED"
    OCCUPIED = "OCCUPIED"
    MAINTENANCE = "MAINTENANCE"


class BookingStatus(str, Enum):
    CONFIRMED = "CONFIRMED"
    CHECKED_IN = "CHECKED_IN"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


ACTIVE_STATUSES = [BookingStatus.CONFIRMED.value, BookingStatus.CHECKED_IN.value]


class PaymentType(str, Enum):
    PREPAID = "PREPAID"
    SETTLEMENT = "SETTLEMENT"
    TOPUP = "TOPUP"
    REFUND = "REFUND"


class PaymentStatus(str, Enum):
    PENDING = "PENDING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    REFUNDED = "REFUNDED"


class NotificationType(str, Enum):
    BOOKING_CONFIRMED = "BOOKING_CONFIRMED"
    BOOKING_CANCELLED = "BOOKING_CANCELLED"
    EXPIRY_REMINDER = "EXPIRY_REMINDER"
    OVERSTAY_ALERT = "OVERSTAY_ALERT"
    LOT_FULL = "LOT_FULL"
    PAYMENT_RECEIPT = "PAYMENT_RECEIPT"
    WAITLIST_AVAILABLE = "WAITLIST_AVAILABLE"
    PASSWORD_RESET = "PASSWORD_RESET"
    WELCOME = "WELCOME"
    BOOKING_EXPIRED = "BOOKING_EXPIRED"


class Channel(str, Enum):
    IN_APP = "IN_APP"
    EMAIL = "EMAIL"
