"""AI/ML-assisted NGO recommendation engine (documentation section 7).

Pipeline
--------
1. Eligibility filters (hard rules) - category, capacity, service radius and
   collection time window. A high score can NEVER override a failed filter.
2. Six normalised (0..1) components are computed for eligible NGOs:
       C  food category compatibility          weight 0.30
       Q  quantity vs. recipient capacity      weight 0.20
       L  location suitability                 weight 0.20
       U  urgency / collection time window     weight 0.15
       N  recipient need priority              weight 0.10
       T  text similarity (TF-IDF + cosine)    weight 0.05
3. S = 0.30C + 0.20Q + 0.20L + 0.15U + 0.10N + 0.05T
4. Eligible NGOs are sorted by S and returned with human-readable reasons.

The output is decision support only. NGO representatives make the final
acceptance decision and food safety is judged by people, not by this module.

This module has no Flask/database dependency so it can be unit-tested alone.
"""
from __future__ import annotations

import math
from datetime import datetime

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

# Illustrative prototype weights from the documentation (must sum to 1.0).
WEIGHTS = {"C": 0.30, "Q": 0.20, "L": 0.20, "U": 0.15, "N": 0.10, "T": 0.05}

# Capacity is stored in "portions per day". Listing quantities are converted
# with these rough prototype assumptions so different units can be compared.
UNIT_TO_PORTIONS = {"portions": 1.0, "packets": 1.0, "items": 1.0, "kg": 4.0, "litres": 3.0}

PRIORITY_SCORE = {"high": 1.0, "medium": 0.6, "low": 0.3}
AVG_SPEED_KMPH = 25.0  # rough city collection speed used for travel-time estimate
DATETIME_FORMAT = "%Y-%m-%dT%H:%M"


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def haversine_km(lat1, lon1, lat2, lon2) -> float:
    """Great-circle distance in kilometres between two coordinates."""
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = p2 - p1
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def to_portions(quantity: float, unit: str) -> float:
    return float(quantity) * UNIT_TO_PORTIONS.get(unit, 1.0)


def parse_dt(value) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.strptime(str(value), DATETIME_FORMAT)


def clamp01(x: float) -> float:
    return max(0.0, min(1.0, float(x)))


def _label(category: str) -> str:
    return category.replace("_", " ")


def text_similarities(listing_text: str, ngo_texts: list[str]) -> list[float]:
    """Cosine similarity of TF-IDF vectors: listing text vs each NGO's needs text."""
    if not ngo_texts:
        return []
    corpus = [listing_text] + ngo_texts
    try:
        matrix = TfidfVectorizer(stop_words="english", sublinear_tf=True).fit_transform(corpus)
    except ValueError:  # empty vocabulary (e.g. only stop-words)
        return [0.0] * len(ngo_texts)
    sims = cosine_similarity(matrix[0:1], matrix[1:]).ravel()
    return [clamp01(s) for s in sims]


# --------------------------------------------------------------------------
# Per-NGO evaluation
# --------------------------------------------------------------------------
def evaluate_ngo(listing: dict, ngo: dict, now: datetime, text_sim: float) -> dict:
    category = listing["category"]
    cat_label = _label(category)
    needs_for_cat = [n for n in ngo.get("needs", []) if n["food_category"] == category]
    supported = category in ngo.get("categories_supported", [])

    fails: list[str] = []

    # ---- eligibility filters -------------------------------------------
    if not ngo.get("is_active", True):
        fails.append("NGO profile is inactive")

    if not (supported or needs_for_cat):
        fails.append(f"Does not accept {cat_label}")

    portions = to_portions(listing["quantity"], listing["unit"])
    capacity = float(ngo.get("capacity") or 0)
    if capacity <= 0 or portions > capacity:
        fails.append(f"Capacity ({capacity:g} portions/day) is below the listing (~{portions:g} portions)")

    distance = None
    lat, lon = listing.get("latitude"), listing.get("longitude")
    if None not in (lat, lon, ngo.get("latitude"), ngo.get("longitude")):
        distance = haversine_km(lat, lon, ngo["latitude"], ngo["longitude"])
    radius = float(ngo.get("service_radius_km") or 15)
    if distance is not None and distance > radius:
        fails.append(f"Outside service radius ({distance:.1f} km > {radius:g} km)")

    hours_left = (parse_dt(listing["available_until"]) - now).total_seconds() / 3600
    travel_h = (distance / AVG_SPEED_KMPH) if distance is not None else 0.0
    if hours_left <= 0:
        fails.append("Collection window has already passed")
    elif travel_h >= hours_left:
        fails.append(f"Cannot be reached in time (~{travel_h:.1f} h travel, {hours_left:.1f} h left)")

    result = {
        "ngo_id": ngo["ngo_id"],
        "name": ngo["name"],
        "distance_km": None if distance is None else round(distance, 2),
        "eligible": not fails,
        "score": 0.0,
        "components": {},
        "reasons": fails,
    }
    if fails:
        return result

    # ---- normalised components (0..1) ----------------------------------
    c = 1.0 if needs_for_cat else 0.6
    ratio = portions / capacity
    q = 1.0 if ratio <= 0.5 else clamp01(1.0 - (ratio - 0.5))
    l = 0.5 if distance is None else clamp01(1.0 - distance / radius)
    u = clamp01(1.0 - travel_h / hours_left)
    n = max((PRIORITY_SCORE.get(x["priority"], 0.3) for x in needs_for_cat), default=0.3)
    t = clamp01(text_sim)

    comps = {"C": c, "Q": q, "L": l, "U": u, "N": n, "T": t}
    score = sum(WEIGHTS[k] * v for k, v in comps.items())

    reasons = []
    if needs_for_cat:
        best = max(needs_for_cat, key=lambda x: PRIORITY_SCORE.get(x["priority"], 0))
        reasons.append(f"Has an explicit {best['priority']}-priority need for {cat_label}")
    else:
        reasons.append(f"Supports {cat_label} (no explicit current need listed)")
    reasons.append(f"Capacity {capacity:g} portions/day covers ~{portions:g} portions ({ratio:.0%} of capacity)")
    if distance is not None:
        reasons.append(f"{distance:.1f} km away (service radius {radius:g} km)")
    reasons.append(f"Can collect with ~{max(hours_left - travel_h, 0):.1f} h to spare")
    reasons.append(f"Description similarity {t:.2f}")

    result.update(score=round(score, 4), components={k: round(v, 3) for k, v in comps.items()}, reasons=reasons)
    return result


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------
def run_matching(listing: dict, ngos: list[dict], now: datetime | None = None) -> list[dict]:
    """Rank NGOs for a listing.

    listing: category, quantity, unit, latitude, longitude, available_until,
             title, description
    ngos:    ngo_id, name, latitude, longitude, capacity, service_radius_km,
             categories_supported (list), is_active, needs (list of dicts with
             food_category, description, priority)

    Returns eligible NGOs sorted by score (highest first) followed by the
    ineligible ones (score 0 with the failure reasons).
    """
    now = now or datetime.now()
    listing_text = f"{listing.get('title', '')} {listing.get('description', '')} {_label(listing['category'])}"
    ngo_texts = [" ".join(n["description"] for n in ngo.get("needs", [])) for ngo in ngos]
    sims = text_similarities(listing_text, ngo_texts)

    results = [evaluate_ngo(listing, ngo, now, sims[i]) for i, ngo in enumerate(ngos)]
    eligible = sorted((r for r in results if r["eligible"]), key=lambda r: (-r["score"], r["distance_km"] or 0))
    ineligible = [r for r in results if not r["eligible"]]
    return eligible + ineligible
