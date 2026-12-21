"""AI-Powered Food Donation, Meal Funding & Redistribution Platform.

Academic prototype (Flask + SQLite + scikit-learn). Uses synthetic data and
simulated pledges - no real payments are processed.
Run:  python app.py        (after `python seed.py` for demo data)
"""
import functools
import json
import re
import secrets
from collections import defaultdict
from datetime import datetime

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

import config
from database import db as database
from models import matching_engine as engine

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
DT_FORMAT = engine.DATETIME_FORMAT

ROLE_HOME = {
    "donor": "donor_dashboard",
    "business": "donor_dashboard",
    "ngo": "ngo_dashboard",
    "contributor": "pledges",
    "admin": "admin_dashboard",
}


def now_str() -> str:
    return datetime.now().strftime(DT_FORMAT)


# ======================================================================
# Domain helpers (module level so seed.py and tests can reuse them)
# ======================================================================
def change_status(db, listing_id, new_status, user_id, note=None):
    """Move a listing to new_status if the transition is valid, and log it."""
    row = db.execute("SELECT status FROM food_listings WHERE listing_id=?", (listing_id,)).fetchone()
    if row is None:
        raise ValueError("Listing not found")
    old = row["status"]
    if new_status not in config.TRANSITIONS.get(old, set()):
        raise ValueError(f"Invalid status change: {old} -> {new_status}")
    db.execute("UPDATE food_listings SET status=?, updated_at=? WHERE listing_id=?",
               (new_status, now_str(), listing_id))
    db.execute("INSERT INTO status_history (listing_id, old_status, new_status, changed_by, changed_at, note) "
               "VALUES (?,?,?,?,?,?)", (listing_id, old, new_status, user_id, now_str(), note))


def expire_overdue(db):
    """Mark listings whose collection window has passed as expired."""
    rows = db.execute("SELECT listing_id FROM food_listings WHERE available_until < ? "
                      "AND status IN ('draft','available','under_review','rejected')", (now_str(),)).fetchall()
    for r in rows:
        change_status(db, r["listing_id"], "expired", None, "Collection window passed")
    if rows:
        db.commit()


def load_ngos(db):
    """Active NGO profiles (with active user accounts) plus their needs."""
    profiles = db.execute("SELECT n.* FROM ngo_profiles n JOIN users u ON u.user_id = n.user_id "
                          "WHERE n.is_active = 1 AND u.is_active = 1").fetchall()
    needs = defaultdict(list)
    for n in db.execute("SELECT * FROM ngo_needs").fetchall():
        needs[n["ngo_id"]].append(dict(n))
    ngos = []
    for p in profiles:
        d = dict(p)
        d["categories_supported"] = [c for c in d["categories_supported"].split(",") if c]
        d["needs"] = needs[d["ngo_id"]]
        ngos.append(d)
    return ngos


def generate_matches(db, listing_id, actor_id=None):
    """Run the recommendation engine and store results as DonationMatch rows."""
    listing = db.execute("SELECT * FROM food_listings WHERE listing_id=?", (listing_id,)).fetchone()
    results = engine.run_matching(dict(listing), load_ngos(db))
    db.execute("DELETE FROM donation_matches WHERE listing_id=?", (listing_id,))
    top_n = config.Config.TOP_N_MATCHES
    kept = 0
    for r in results:
        if r["eligible"]:
            if kept >= top_n:
                continue
            kept += 1
        db.execute("INSERT INTO donation_matches (listing_id, ngo_id, score, components, reasons, match_status) "
                   "VALUES (?,?,?,?,?,?)",
                   (listing_id, r["ngo_id"], r["score"], json.dumps(r["components"]),
                    json.dumps(r["reasons"]), "pending" if r["eligible"] else "ineligible"))
    if kept and listing["status"] == "available":
        change_status(db, listing_id, "under_review", actor_id,
                      f"{kept} recommended NGO(s) notified for review")
    return kept


def create_listing_record(db, donor_id, donor_type, data, publish=True):
    cur = db.execute(
        "INSERT INTO food_listings (donor_id, donor_type, title, description, category, quantity, unit, "
        "location, latitude, longitude, available_until, safety_confirmed, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 'draft')",
        (donor_id, donor_type, data["title"], data["description"], data["category"], data["quantity"],
         data["unit"], data["location"], data["latitude"], data["longitude"], data["available_until"],
         1 if data.get("safety_confirmed", True) else 0))
    listing_id = cur.lastrowid
    db.execute("INSERT INTO status_history (listing_id, old_status, new_status, changed_by, note) "
               "VALUES (?,?,?,?,?)", (listing_id, None, "draft", donor_id, "Listing created"))
    if publish:
        change_status(db, listing_id, "available", donor_id, "Listing published")
        generate_matches(db, listing_id, donor_id)
    return listing_id


def validate_listing_form(form):
    """Server-side validation. Returns (clean_data, errors)."""
    errors, data = {}, {}
    data["title"] = form.get("title", "").strip()
    if not data["title"]:
        errors["title"] = "Title is required."
    elif len(data["title"]) > 100:
        errors["title"] = "Title must be 100 characters or fewer."

    data["description"] = form.get("description", "").strip()
    if len(data["description"]) > 500:
        errors["description"] = "Description must be 500 characters or fewer."

    data["category"] = form.get("category", "")
    if data["category"] not in config.CATEGORIES:
        errors["category"] = "Choose a valid category."

    try:
        data["quantity"] = float(form.get("quantity", ""))
        if not data["quantity"] > 0 or data["quantity"] > 100000:
            raise ValueError
    except ValueError:
        data["quantity"] = None
        errors["quantity"] = "Quantity must be a positive number."

    data["unit"] = form.get("unit", "")
    if data["unit"] not in config.UNITS:
        errors["unit"] = "Choose a valid unit."

    data["location"] = form.get("location", "")
    if data["location"] not in config.AREAS:
        errors["location"] = "Choose a valid area."
        data["latitude"] = data["longitude"] = None
    else:
        data["latitude"], data["longitude"] = config.AREAS[data["location"]]

    raw_dt = form.get("available_until", "")
    try:
        dt = datetime.strptime(raw_dt, DT_FORMAT)
        data["available_until"] = dt.strftime(DT_FORMAT)
        if dt <= datetime.now():
            errors["available_until"] = "Collection deadline must be in the future."
    except ValueError:
        data["available_until"] = raw_dt
        errors["available_until"] = "Enter a valid date and time."

    data["safety_confirmed"] = form.get("safety_confirmed") == "on"
    if not data["safety_confirmed"]:
        errors["safety_confirmed"] = "Please confirm the food-safety declaration."
    return data, errors


def safe_next(target):
    return target if target and target.startswith("/") and not target.startswith("//") else None


# ======================================================================
# Application factory
# ======================================================================
def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_object(config.Config)
    if test_config:
        app.config.update(test_config)
    database.init_app(app)

    # ------------------------------------------------------------------
    # Auth helpers
    # ------------------------------------------------------------------
    def roles_required(*roles):
        def decorator(view):
            @functools.wraps(view)
            def wrapped(*args, **kwargs):
                if g.user is None:
                    flash("Please log in to continue.", "warning")
                    return redirect(url_for("login", next=request.path))
                if roles and g.user["role"] not in roles:
                    abort(403)
                return view(*args, **kwargs)
            return wrapped
        return decorator

    login_required = roles_required()

    def current_ngo(db):
        if g.user and g.user["role"] == "ngo":
            return db.execute("SELECT * FROM ngo_profiles WHERE user_id=?", (g.user["user_id"],)).fetchone()
        return None

    # ------------------------------------------------------------------
    # Request hooks, CSRF, template helpers
    # ------------------------------------------------------------------
    @app.before_request
    def load_user_and_check_csrf():
        g.user = None
        uid = session.get("user_id")
        if uid:
            user = database.get_db().execute("SELECT * FROM users WHERE user_id=? AND is_active=1", (uid,)).fetchone()
            if user is None:
                session.clear()
            g.user = user
        if request.method == "POST" and app.config["CSRF_ENABLED"]:
            sent = request.form.get("csrf_token", "")
            expected = session.get("_csrf", "")
            if not expected or not secrets.compare_digest(sent, expected):
                abort(400, "Invalid or missing CSRF token. Please reload the page and try again.")

    def csrf_token():
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_hex(16)
        return session["_csrf"]

    @app.context_processor
    def inject_globals():
        return dict(csrf_token=csrf_token, current_user=g.get("user"), CATEGORIES=config.CATEGORIES,
                    UNITS=config.UNITS, AREAS=config.AREAS, ROLE_HOME=ROLE_HOME)

    status_colors = {"draft": "secondary", "available": "primary", "under_review": "info", "accepted": "success",
                     "collected": "success", "completed": "dark", "rejected": "danger", "expired": "warning",
                     "cancelled": "secondary", "pending": "info", "superseded": "secondary", "ineligible": "light"}

    @app.template_filter("badge")
    def badge(status):
        return status_colors.get(status, "secondary")

    @app.template_filter("pretty")
    def pretty(value):
        return str(value).replace("_", " ").capitalize() if value else ""

    @app.template_filter("dt")
    def fmt_dt(value):
        if not value:
            return ""
        for fmt in (DT_FORMAT, "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(value, fmt).strftime("%d %b %Y, %H:%M")
            except ValueError:
                continue
        return value

    @app.template_filter("tojson_load")
    def tojson_load(value):
        return json.loads(value)

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    def http_error(err):
        return render_template("error.html", error=err), err.code

    # ------------------------------------------------------------------
    # Public pages & authentication
    # ------------------------------------------------------------------
    @app.route("/")
    def index():
        db = database.get_db()
        stats = {
            "listings": db.execute("SELECT COUNT(*) FROM food_listings").fetchone()[0],
            "ngos": db.execute("SELECT COUNT(*) FROM ngo_profiles WHERE is_active=1").fetchone()[0],
            "pledges": db.execute("SELECT COUNT(*) FROM funding_pledges").fetchone()[0],
        }
        return render_template("index.html", stats=stats)

    @app.route("/register", methods=["GET", "POST"])
    def register():
        form, errors = {}, {}
        if request.method == "POST":
            form = request.form
            name = form.get("name", "").strip()
            email = form.get("email", "").strip().lower()
            password = form.get("password", "")
            role = form.get("role", "")
            if not name or len(name) > 80:
                errors["name"] = "Name is required (max 80 characters)."
            if not EMAIL_RE.match(email):
                errors["email"] = "Enter a valid email address."
            if len(password) < 8 or not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
                errors["password"] = "Password needs at least 8 characters with letters and digits."
            if password != form.get("confirm", ""):
                errors["confirm"] = "Passwords do not match."
            if role not in config.REGISTRABLE_ROLES:
                errors["role"] = "Choose a valid role."
            db = database.get_db()
            if "email" not in errors and db.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
                errors["email"] = "This email is already registered."
            if not errors:
                db.execute("INSERT INTO users (name, email, password_hash, role) VALUES (?,?,?,?)",
                           (name, email, generate_password_hash(password), role))
                db.commit()
                flash("Account created. Please log in.", "success")
                return redirect(url_for("login"))
        return render_template("register.html", form=form, errors=errors, roles=config.REGISTRABLE_ROLES)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            user = database.get_db().execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
            if user and user["is_active"] and check_password_hash(user["password_hash"], request.form.get("password", "")):
                session.clear()
                session["user_id"] = user["user_id"]
                flash(f"Welcome, {user['name']}.", "success")
                return redirect(safe_next(request.args.get("next")) or url_for(ROLE_HOME[user["role"]]))
            flash("Invalid email or password, or the account is disabled.", "danger")
        return render_template("login.html")

    @app.route("/logout", methods=["POST"])
    def logout():
        session.clear()
        flash("You have been logged out.", "info")
        return redirect(url_for("index"))

    @app.route("/dashboard")
    @login_required
    def dashboard():
        return redirect(url_for(ROLE_HOME[g.user["role"]]))

    # ------------------------------------------------------------------
    # Donor / business: listings
    # ------------------------------------------------------------------
    @app.route("/donor")
    @roles_required("donor", "business")
    def donor_dashboard():
        db = database.get_db()
        expire_overdue(db)
        listings = db.execute("SELECT * FROM food_listings WHERE donor_id=? ORDER BY created_at DESC, listing_id DESC",
                              (g.user["user_id"],)).fetchall()
        counts = defaultdict(int)
        for l in listings:
            counts[l["status"]] += 1
        return render_template("donor_dashboard.html", listings=listings, counts=counts)

    @app.route("/listings/new", methods=["GET", "POST"])
    @roles_required("donor", "business")
    def listing_new():
        form, errors = {}, {}
        if request.method == "POST":
            data, errors = validate_listing_form(request.form)
            form = request.form
            if not errors:
                db = database.get_db()
                donor_type = "business" if g.user["role"] == "business" else "individual"
                publish = request.form.get("submit_action") != "draft"
                lid = create_listing_record(db, g.user["user_id"], donor_type, data, publish)
                db.commit()
                flash("Listing published and NGO recommendations generated." if publish else "Draft saved.", "success")
                return redirect(url_for("listing_detail", listing_id=lid))
        return render_template("listing_form.html", form=form, errors=errors, editing=False)

    def get_listing_or_404(db, listing_id):
        listing = db.execute("SELECT l.*, u.name AS donor_name, u.email AS donor_email FROM food_listings l "
                             "JOIN users u ON u.user_id = l.donor_id WHERE listing_id=?", (listing_id,)).fetchone()
        if listing is None:
            abort(404)
        return listing

    def is_owner_or_admin(listing):
        return g.user["role"] == "admin" or listing["donor_id"] == g.user["user_id"]

    @app.route("/listings/<int:listing_id>")
    @login_required
    def listing_detail(listing_id):
        db = database.get_db()
        expire_overdue(db)
        listing = get_listing_or_404(db, listing_id)
        owner = is_owner_or_admin(listing)
        ngo = current_ngo(db)

        query = ("SELECT m.*, n.name AS ngo_name, n.area AS ngo_area FROM donation_matches m "
                 "JOIN ngo_profiles n ON n.ngo_id = m.ngo_id WHERE m.listing_id=? ")
        params = [listing_id]
        if not owner:
            if ngo is None:
                abort(403)
            query += "AND m.ngo_id=? AND m.match_status != 'ineligible' "
            params.append(ngo["ngo_id"])
        query += "ORDER BY (m.match_status='ineligible'), m.score DESC"
        matches = [dict(m, components=json.loads(m["components"]), reasons=json.loads(m["reasons"]))
                   for m in db.execute(query, params).fetchall()]
        if not owner and not matches:
            abort(403)

        accepted = next((m for m in matches if m["match_status"] == "accepted"), None)
        is_accepted_ngo = bool(ngo and accepted and accepted["ngo_id"] == ngo["ngo_id"])
        history = db.execute("SELECT h.*, u.name AS who FROM status_history h LEFT JOIN users u ON u.user_id=h.changed_by "
                             "WHERE listing_id=? ORDER BY history_id", (listing_id,)).fetchall()
        transitions = config.TRANSITIONS[listing["status"]]
        return render_template("listing_detail.html", listing=listing, matches=matches, history=history,
                               owner=owner, my_ngo=ngo, is_accepted_ngo=is_accepted_ngo,
                               show_contact=owner or is_accepted_ngo, transitions=transitions,
                               editable=owner and g.user["role"] != "admin"
                               and listing["status"] in ("draft", "available", "under_review", "rejected"))

    @app.route("/listings/<int:listing_id>/edit", methods=["GET", "POST"])
    @roles_required("donor", "business")
    def listing_edit(listing_id):
        db = database.get_db()
        listing = get_listing_or_404(db, listing_id)
        if listing["donor_id"] != g.user["user_id"]:
            abort(403)
        if listing["status"] not in ("draft", "available", "under_review", "rejected"):
            flash("This listing can no longer be edited.", "warning")
            return redirect(url_for("listing_detail", listing_id=listing_id))
        errors, form = {}, dict(listing)
        if request.method == "POST":
            form = request.form
            data, errors = validate_listing_form(request.form)
            if not errors:
                db.execute("UPDATE food_listings SET title=?, description=?, category=?, quantity=?, unit=?, "
                           "location=?, latitude=?, longitude=?, available_until=?, safety_confirmed=1, updated_at=? "
                           "WHERE listing_id=?",
                           (data["title"], data["description"], data["category"], data["quantity"], data["unit"],
                            data["location"], data["latitude"], data["longitude"], data["available_until"],
                            now_str(), listing_id))
                if listing["status"] in ("under_review", "rejected"):
                    change_status(db, listing_id, "available", g.user["user_id"], "Listing edited; matching re-run")
                if listing["status"] != "draft":
                    generate_matches(db, listing_id, g.user["user_id"])
                db.commit()
                flash("Listing updated.", "success")
                return redirect(url_for("listing_detail", listing_id=listing_id))
        return render_template("listing_form.html", form=form, errors=errors, editing=True, listing=listing)

    ACTIONS = {"publish": "available", "reopen": "available", "cancel": "cancelled",
               "collect": "collected", "complete": "completed"}

    @app.route("/listings/<int:listing_id>/status", methods=["POST"])
    @login_required
    def listing_status(listing_id):
        db = database.get_db()
        expire_overdue(db)
        listing = get_listing_or_404(db, listing_id)
        action = request.form.get("action", "")
        if action not in ACTIONS:
            abort(400)
        owner = is_owner_or_admin(listing)
        ngo = current_ngo(db)
        accepted_ngo = bool(ngo and db.execute(
            "SELECT 1 FROM donation_matches WHERE listing_id=? AND ngo_id=? AND match_status='accepted'",
            (listing_id, ngo["ngo_id"])).fetchone())
        allowed = owner or (accepted_ngo and action in ("collect", "complete"))
        if not allowed:
            abort(403)
        try:
            change_status(db, listing_id, ACTIONS[action], g.user["user_id"], request.form.get("note") or None)
            if action in ("publish", "reopen"):
                n = generate_matches(db, listing_id, g.user["user_id"])
                flash(f"{n} eligible NGO(s) recommended." if n else "No eligible NGO found right now.", "info")
            db.commit()
            flash(f"Status updated to '{ACTIONS[action].replace('_', ' ')}'.", "success")
        except ValueError as exc:
            db.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("listing_detail", listing_id=listing_id))

    # ------------------------------------------------------------------
    # NGO: profile, needs, reviewing recommendations
    # ------------------------------------------------------------------
    @app.route("/ngo")
    @roles_required("ngo")
    def ngo_dashboard():
        db = database.get_db()
        expire_overdue(db)
        ngo = current_ngo(db)
        if ngo is None:
            flash("Complete your organisation profile to start receiving recommendations.", "info")
            return redirect(url_for("ngo_profile"))
        base = ("SELECT m.*, l.title, l.category, l.quantity, l.unit, l.location, l.available_until, l.status AS listing_status "
                "FROM donation_matches m JOIN food_listings l ON l.listing_id = m.listing_id WHERE m.ngo_id=? ")
        pending = db.execute(base + "AND m.match_status='pending' AND l.status='under_review' "
                             "ORDER BY m.score DESC", (ngo["ngo_id"],)).fetchall()
        active = db.execute(base + "AND m.match_status='accepted' ORDER BY l.available_until", (ngo["ngo_id"],)).fetchall()
        declined = db.execute(base + "AND m.match_status='rejected' ORDER BY m.responded_at DESC LIMIT 10",
                              (ngo["ngo_id"],)).fetchall()
        needs = db.execute("SELECT * FROM ngo_needs WHERE ngo_id=?", (ngo["ngo_id"],)).fetchall()
        return render_template("ngo_dashboard.html", ngo=ngo, pending=pending, active=active,
                               declined=declined, needs=needs)

    @app.route("/ngo/profile", methods=["GET", "POST"])
    @roles_required("ngo")
    def ngo_profile():
        db = database.get_db()
        ngo = current_ngo(db)
        errors, form = {}, dict(ngo) if ngo else {}
        selected = ngo["categories_supported"].split(",") if ngo else []
        needs = db.execute("SELECT * FROM ngo_needs WHERE ngo_id=?", (ngo["ngo_id"],)).fetchall() if ngo else []
        if request.method == "POST":
            form = request.form
            selected = [c for c in request.form.getlist("categories") if c in config.CATEGORIES]
            name = form.get("name", "").strip()
            area = form.get("area", "")
            if not name or len(name) > 100:
                errors["name"] = "Organisation name is required (max 100 characters)."
            if area not in config.AREAS:
                errors["area"] = "Choose a valid area."
            try:
                capacity = int(form.get("capacity", ""))
                if capacity <= 0:
                    raise ValueError
            except ValueError:
                errors["capacity"] = "Capacity must be a positive whole number."
            try:
                radius = float(form.get("service_radius_km", ""))
                if not 0 < radius <= 100:
                    raise ValueError
            except ValueError:
                errors["service_radius_km"] = "Service radius must be between 0 and 100 km."
            if not selected:
                errors["categories"] = "Select at least one category you can accept."
            if not errors:
                lat, lon = config.AREAS[area]
                values = (name, form.get("address", "").strip()[:200], area, lat, lon, capacity, radius, ",".join(selected))
                if ngo:
                    db.execute("UPDATE ngo_profiles SET name=?, address=?, area=?, latitude=?, longitude=?, capacity=?, "
                               "service_radius_km=?, categories_supported=? WHERE ngo_id=?", values + (ngo["ngo_id"],))
                else:
                    db.execute("INSERT INTO ngo_profiles (name, address, area, latitude, longitude, capacity, "
                               "service_radius_km, categories_supported, user_id) VALUES (?,?,?,?,?,?,?,?,?)",
                               values + (g.user["user_id"],))
                db.commit()
                flash("Profile saved.", "success")
                return redirect(url_for("ngo_dashboard"))
        return render_template("ngo_profile.html", form=form, errors=errors, selected=selected, ngo=ngo,
                               needs=needs, priorities=config.PRIORITIES)

    @app.route("/ngo/needs/add", methods=["POST"])
    @roles_required("ngo")
    def ngo_need_add():
        db = database.get_db()
        ngo = current_ngo(db)
        if ngo is None:
            abort(403)
        category, desc = request.form.get("food_category", ""), request.form.get("description", "").strip()
        priority = request.form.get("priority", "")
        if category not in config.CATEGORIES or priority not in config.PRIORITIES or not desc or len(desc) > 300:
            flash("Provide a category, priority and a description (max 300 characters).", "danger")
        else:
            db.execute("INSERT INTO ngo_needs (ngo_id, food_category, description, priority) VALUES (?,?,?,?)",
                       (ngo["ngo_id"], category, desc, priority))
            db.commit()
            flash("Need added.", "success")
        return redirect(url_for("ngo_profile"))

    @app.route("/ngo/needs/<int:need_id>/delete", methods=["POST"])
    @roles_required("ngo")
    def ngo_need_delete(need_id):
        db = database.get_db()
        ngo = current_ngo(db)
        db.execute("DELETE FROM ngo_needs WHERE need_id=? AND ngo_id=?", (need_id, ngo["ngo_id"] if ngo else -1))
        db.commit()
        flash("Need removed.", "info")
        return redirect(url_for("ngo_profile"))

    @app.route("/matches/<int:match_id>/respond", methods=["POST"])
    @roles_required("ngo")
    def match_respond(match_id):
        db = database.get_db()
        expire_overdue(db)
        ngo = current_ngo(db)
        match = db.execute("SELECT * FROM donation_matches WHERE match_id=?", (match_id,)).fetchone()
        if match is None or ngo is None or match["ngo_id"] != ngo["ngo_id"]:
            abort(403)
        decision = request.form.get("decision")
        if decision not in ("accept", "reject"):
            abort(400)
        listing = db.execute("SELECT * FROM food_listings WHERE listing_id=?", (match["listing_id"],)).fetchone()
        if match["match_status"] != "pending" or listing["status"] != "under_review":
            flash("This recommendation can no longer be answered.", "warning")
            return redirect(url_for("ngo_dashboard"))
        uid, lid = g.user["user_id"], match["listing_id"]
        try:
            if decision == "accept":
                db.execute("UPDATE donation_matches SET match_status='accepted', responded_at=? WHERE match_id=?",
                           (now_str(), match_id))
                db.execute("UPDATE donation_matches SET match_status='superseded' WHERE listing_id=? "
                           "AND match_id != ? AND match_status='pending'", (lid, match_id))
                change_status(db, lid, "accepted", uid, f"Accepted by {ngo['name']}")
                flash("Donation accepted. Donor contact details are now visible on the listing.", "success")
            else:
                db.execute("UPDATE donation_matches SET match_status='rejected', responded_at=? WHERE match_id=?",
                           (now_str(), match_id))
                if not db.execute("SELECT 1 FROM donation_matches WHERE listing_id=? AND match_status='pending'",
                                  (lid,)).fetchone():
                    change_status(db, lid, "rejected", uid, f"Declined by {ngo['name']}; no pending recommendations left")
                flash("Recommendation declined.", "info")
            db.commit()
        except ValueError as exc:
            db.rollback()
            flash(str(exc), "danger")
        return redirect(url_for("ngo_dashboard"))

    # ------------------------------------------------------------------
    # Contributor: simulated meal-funding pledges
    # ------------------------------------------------------------------
    @app.route("/pledges", methods=["GET", "POST"])
    @roles_required("contributor")
    def pledges():
        db = database.get_db()
        errors, form = {}, {}
        if request.method == "POST":
            form = request.form
            try:
                amount = float(form.get("amount", ""))
                if not 0 < amount <= 1_000_000:
                    raise ValueError
            except ValueError:
                errors["amount"] = "Amount must be a positive number (max 1,000,000)."
            purpose = form.get("purpose", "")
            if purpose not in config.PLEDGE_PURPOSES:
                errors["purpose"] = "Choose a valid purpose."
            ngo_id = form.get("ngo_id") or None
            if ngo_id is not None and not db.execute("SELECT 1 FROM ngo_profiles WHERE ngo_id=?", (ngo_id,)).fetchone():
                errors["ngo_id"] = "Choose a valid organisation."
            if not errors:
                db.execute("INSERT INTO funding_pledges (contributor_id, ngo_id, amount, purpose, note) VALUES (?,?,?,?,?)",
                           (g.user["user_id"], ngo_id, amount, purpose, form.get("note", "").strip()[:200]))
                db.commit()
                flash("Simulated pledge recorded. No payment was processed.", "success")
                return redirect(url_for("pledges"))
        mine = db.execute("SELECT p.*, n.name AS ngo_name FROM funding_pledges p LEFT JOIN ngo_profiles n ON n.ngo_id=p.ngo_id "
                          "WHERE contributor_id=? ORDER BY pledge_id DESC", (g.user["user_id"],)).fetchall()
        ngos = db.execute("SELECT ngo_id, name FROM ngo_profiles WHERE is_active=1 ORDER BY name").fetchall()
        total = sum(p["amount"] for p in mine)
        return render_template("pledges.html", form=form, errors=errors, pledges=mine, ngos=ngos, total=total,
                               purposes=config.PLEDGE_PURPOSES)

    # ------------------------------------------------------------------
    # Administrator
    # ------------------------------------------------------------------
    @app.route("/admin")
    @roles_required("admin")
    def admin_dashboard():
        db = database.get_db()
        expire_overdue(db)
        one = lambda sql: db.execute(sql).fetchone()[0]
        stats = {
            "users": one("SELECT COUNT(*) FROM users"),
            "ngos": one("SELECT COUNT(*) FROM ngo_profiles"),
            "listings": one("SELECT COUNT(*) FROM food_listings"),
            "pledges": one("SELECT COUNT(*) FROM funding_pledges"),
            "pledge_total": one("SELECT COALESCE(SUM(amount),0) FROM funding_pledges"),
        }
        by_status = db.execute("SELECT status, COUNT(*) AS n FROM food_listings GROUP BY status ORDER BY n DESC").fetchall()
        users = db.execute("SELECT * FROM users ORDER BY user_id").fetchall()
        listings = db.execute("SELECT l.*, u.name AS donor_name FROM food_listings l JOIN users u ON u.user_id=l.donor_id "
                              "ORDER BY listing_id DESC").fetchall()
        pledges_ = db.execute("SELECT p.*, u.name AS contributor, n.name AS ngo_name FROM funding_pledges p "
                              "JOIN users u ON u.user_id=p.contributor_id LEFT JOIN ngo_profiles n ON n.ngo_id=p.ngo_id "
                              "ORDER BY pledge_id DESC LIMIT 20").fetchall()
        return render_template("admin_dashboard.html", stats=stats, by_status=by_status, users=users,
                               listings=listings, pledges=pledges_)

    @app.route("/admin/users/<int:user_id>/toggle", methods=["POST"])
    @roles_required("admin")
    def admin_toggle_user(user_id):
        if user_id == g.user["user_id"]:
            flash("You cannot disable your own account.", "warning")
            return redirect(url_for("admin_dashboard"))
        db = database.get_db()
        db.execute("UPDATE users SET is_active = 1 - is_active WHERE user_id=?", (user_id,))
        db.commit()
        flash("User status updated.", "success")
        return redirect(url_for("admin_dashboard"))

    return app


if __name__ == "__main__":
    create_app().run(debug=True)
