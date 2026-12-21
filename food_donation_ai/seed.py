"""Load clearly-labelled FICTIONAL demonstration data.

Usage:  python seed.py            # add demo data to the existing database
        python seed.py --reset    # delete the database first
Demo logins (see README): admin@demo.test / Admin@1234, others / Demo@1234
"""
import os
import sys
from datetime import datetime, timedelta

import pandas as pd
from werkzeug.security import generate_password_hash

import config
from app import create_app, create_listing_record, DT_FORMAT
from database import db as database

DATA = os.path.join(config.BASE_DIR, "datasets")
ADMIN_PASSWORD, DEMO_PASSWORD = "Admin@1234", "Demo@1234"


def add_user(db, name, email, role, password):
    cur = db.execute("INSERT INTO users (name, email, password_hash, role) VALUES (?,?,?,?)",
                     (name, email, generate_password_hash(password), role))
    return cur.lastrowid


def seed(app):
    with app.app_context():
        db = database.get_db()
        if db.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
            print("Database already has users - skipping (use --reset to start over).")
            return
        add_user(db, "Demo Admin", "admin@demo.test", "admin", ADMIN_PASSWORD)
        donors = {
            "individual": add_user(db, "Demo Individual Donor", "donor@demo.test", "donor", DEMO_PASSWORD),
            "business": add_user(db, "Demo Business Donor", "business@demo.test", "business", DEMO_PASSWORD),
        }
        contributors = {f"demo_contributor_{i}": add_user(db, f"Demo Contributor {i}", f"contributor{i}@demo.test",
                                                          "contributor", DEMO_PASSWORD) for i in (1, 2)}

        # NGOs ------------------------------------------------------------
        ngo_ids = {}
        for r in pd.read_csv(os.path.join(DATA, "sample_ngos.csv")).itertuples():
            uid = add_user(db, f"Rep of {r.organisation_name}", f"ngo{r.ngo_id}@demo.test", "ngo", DEMO_PASSWORD)
            cur = db.execute(
                "INSERT INTO ngo_profiles (user_id, name, area, latitude, longitude, capacity, service_radius_km, "
                "categories_supported) VALUES (?,?,?,?,?,?,?,?)",
                (uid, r.organisation_name, r.area, r.latitude, r.longitude, int(r.capacity),
                 float(r.service_radius_km), r.categories_supported.replace("|", ",")))
            ngo_ids[r.ngo_id] = cur.lastrowid
        for r in pd.read_csv(os.path.join(DATA, "sample_ngo_needs.csv")).itertuples():
            db.execute("INSERT INTO ngo_needs (ngo_id, food_category, description, priority) VALUES (?,?,?,?)",
                       (ngo_ids[r.ngo_id], r.food_category, r.description, r.priority))

        # Pledges (simulated) --------------------------------------------
        for r in pd.read_csv(os.path.join(DATA, "sample_pledges.csv")).itertuples():
            db.execute("INSERT INTO funding_pledges (contributor_id, amount, purpose, status, created_at) VALUES (?,?,?,?,?)",
                       (contributors[r.contributor_reference], float(r.amount), r.purpose,
                        "recorded (simulated)", f"{r.pledge_date} 10:00:00"))

        # Listings (deadlines are relative to "now" so demos always work) ---
        for r in pd.read_csv(os.path.join(DATA, "sample_food_listings.csv")).itertuples():
            deadline = (datetime.now() + timedelta(hours=float(r.available_hours_from_now))).strftime(DT_FORMAT)
            data = dict(title=r.food_title, description=r.description, category=r.category, quantity=float(r.quantity),
                        unit=r.unit, location=r.area, latitude=float(r.latitude), longitude=float(r.longitude),
                        available_until=deadline, safety_confirmed=True)
            create_listing_record(db, donors[r.donor_type], r.donor_type, data, publish=True)
        db.commit()
        print("Seeded demo data. Logins: admin@demo.test / Admin@1234 ; donor@demo.test, business@demo.test, "
              "contributor1@demo.test, ngo1@demo.test ... ngo8@demo.test / Demo@1234")


if __name__ == "__main__":
    if "--reset" in sys.argv and os.path.exists(config.Config.DATABASE):
        os.remove(config.Config.DATABASE)
    seed(create_app())
