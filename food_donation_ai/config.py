"""Application configuration and shared reference data."""
import os

from models.matching_engine import UNIT_TO_PORTIONS

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


class Config:
    # Set SECRET_KEY in the environment for anything beyond local demonstration.
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-change-me")
    DATABASE = os.environ.get("DATABASE", os.path.join(BASE_DIR, "database", "food_donation.db"))
    CSRF_ENABLED = True
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    TOP_N_MATCHES = 5  # how many eligible NGOs are stored as recommendations


ROLES = ["donor", "business", "contributor", "ngo", "admin"]
REGISTRABLE_ROLES = {
    "donor": "Individual donor",
    "business": "Business donor (restaurant, bakery, supermarket, event)",
    "contributor": "Contributor (meal-funding pledges)",
    "ngo": "NGO representative",
}

CATEGORIES = {
    "prepared_meals": "Prepared meals",
    "vegetables_fruits": "Vegetables & fruits",
    "groceries": "Groceries",
    "bakery": "Bakery items",
    "packaged_food": "Packaged food",
}
UNITS = list(UNIT_TO_PORTIONS)

# Approximate area centroids (Coimbatore) so users pick an area instead of
# typing coordinates. Values are approximate and for demonstration only.
AREAS = {
    "RS Puram": (11.0070, 76.9500),
    "Gandhipuram": (11.0183, 76.9725),
    "Peelamedu": (11.0243, 77.0030),
    "Saibaba Colony": (11.0330, 76.9400),
    "Singanallur": (10.9985, 77.0300),
    "Ukkadam": (10.9900, 76.9600),
    "Vadavalli": (11.0260, 76.9040),
    "Race Course": (10.9960, 76.9720),
}

PLEDGE_PURPOSES = ["Daily community meals", "Children's nutrition", "Elderly care", "Emergency relief"]
PRIORITIES = ["high", "medium", "low"]

STATUSES = ["draft", "available", "under_review", "accepted", "collected",
            "completed", "rejected", "expired", "cancelled"]

# Valid listing lifecycle transitions (documentation section 5.4).
TRANSITIONS = {
    "draft": {"available", "cancelled", "expired"},
    "available": {"under_review", "cancelled", "expired"},
    "under_review": {"available", "accepted", "rejected", "cancelled", "expired"},
    "accepted": {"collected", "cancelled"},
    "collected": {"completed"},
    "rejected": {"available", "cancelled", "expired"},
    "completed": set(),
    "cancelled": set(),
    "expired": set(),
}
