# AI-Powered Food Donation, Meal Funding & Redistribution Platform

Academic mini project (MCA Sem III, Bharathiar University) — Flask + SQLite + scikit-learn.
All organisations, users, donations and pledges are **fictional demo data**. **No real payments** are processed.
AI recommendations are decision support only; people make the final acceptance and food-safety decisions.

## Quick start (Linux / macOS)

```bash
cd food_donation_ai
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python seed.py --reset      # creates the SQLite DB and loads synthetic demo data
python app.py               # open http://127.0.0.1:5000
```

Windows: `venv\Scripts\activate` instead of `source venv/bin/activate`.

Run the tests: `python -m unittest discover -s tests`

### Demo logins (created by `seed.py`)

| Role | Email | Password |
|---|---|---|
| Admin | admin@demo.test | Admin@1234 |
| Individual donor | donor@demo.test | Demo@1234 |
| Business donor | business@demo.test | Demo@1234 |
| Contributor | contributor1@demo.test | Demo@1234 |
| NGO representative | ngo1@demo.test … ngo8@demo.test | Demo@1234 |

## Project structure

```
food_donation_ai/
├── app.py                    Flask app factory, routes, auth, status workflow
├── config.py                 Settings, categories, areas, status transitions
├── seed.py                   Loads datasets/*.csv as demo data
├── requirements.txt
├── database/
│   ├── schema.sql            Tables: users, ngo_profiles, ngo_needs, food_listings,
│   │                         donation_matches, funding_pledges, status_history
│   └── db.py                 SQLite connection helpers
├── models/matching_engine.py Eligibility filters + TF-IDF/cosine + weighted score
├── templates/                Bootstrap 5 pages (base, index, login, register, dashboards, ...)
├── static/{css,js,images}/
├── datasets/                 sample_ngos.csv, sample_ngo_needs.csv,
│                             sample_food_listings.csv, sample_pledges.csv
└── tests/test_app.py         Unit, integration and scenario tests (TC-01 … TC-10)
```

## How the matching works (`models/matching_engine.py`)

1. **Eligibility first** — an NGO is excluded if it does not accept the category, its capacity is below the
   quantity, the donor is outside its service radius, or it cannot reach the pickup before the deadline.
   A high score can never override a failed filter.
2. **Components (each 0–1):** C category, Q quantity/capacity, L location, U urgency/time window,
   N need priority, T text similarity (TF-IDF + cosine between the listing text and the NGO's needs).
3. **Score:** `S = 0.30C + 0.20Q + 0.20L + 0.15U + 0.10N + 0.05T`
4. Top 5 eligible NGOs are stored with human-readable reasons; ineligible ones are stored with the reason for exclusion.

Prototype assumptions (adjust in the code): NGO capacity is in *portions/day*; units convert to portions
(1 kg ≈ 4, 1 litre ≈ 3); travel speed 25 km/h; distance is straight-line (haversine), not road distance.
Weights are illustrative and should be evaluated — report this as qualitative scenario testing unless you build a labelled test set.

## Workflow

Donor/business publishes a listing → matching runs → listing is *Under review* → NGO accepts or declines →
*Accepted* → *Collected* → *Completed* (every change is logged in the status history).
Other outcomes: Rejected (all NGOs declined), Expired (deadline passed), Cancelled.
Donor contact details are shown to an NGO only after it accepts.

## Security & responsible-use features

Password hashing (Werkzeug), server-side validation, role-based route protection, CSRF tokens on all POST forms,
open-redirect protection, parameterised SQL, donor food-safety declaration, privacy-minimal data.
Before any public deployment: set `SECRET_KEY`, serve over HTTPS and turn off debug mode.

## Demonstration script (Appendix B)

1. Log in as `business@demo.test`, create a listing → open it to see the ranked NGOs and the score breakdown.
2. Log in as `ngo1@demo.test` (or whichever NGO ranks first) → accept the recommendation.
3. Mark collected/completed and show the status history timeline.
4. Log in as `contributor1@demo.test` → record a simulated pledge (note the "no payment" banner).
5. Log in as `admin@demo.test` → show counts, users, listings and pledges.
