"""Unit, integration and scenario tests (documentation section 9). Run: python -m unittest discover -s tests"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import DT_FORMAT, create_app  # noqa: E402
from models import matching_engine as engine  # noqa: E402
from database import db as database  # noqa: E402


def future(hours):
    return (datetime.now() + timedelta(hours=hours)).strftime(DT_FORMAT)


def make_ngo(ngo_id=1, **kw):
    base = dict(ngo_id=ngo_id, name=f"NGO {ngo_id}", latitude=11.00, longitude=76.96, capacity=100,
                service_radius_km=15, categories_supported=["prepared_meals"], is_active=True,
                needs=[dict(food_category="prepared_meals", description="cooked rice meals", priority="high")])
    base.update(kw)
    return base


LISTING = dict(title="Cooked rice", description="cooked rice and curry", category="prepared_meals", quantity=40,
               unit="portions", latitude=11.01, longitude=76.97, available_until=future(5))


class MatchingEngineTests(unittest.TestCase):
    def test_weights_sum_to_one(self):
        self.assertAlmostEqual(sum(engine.WEIGHTS.values()), 1.0)

    def test_compatible_ngo_is_ranked(self):  # TC-06
        res = engine.run_matching(LISTING, [make_ngo(1), make_ngo(2, latitude=11.05, longitude=77.0)])
        self.assertTrue(all(r["eligible"] for r in res))
        self.assertEqual(res[0]["ngo_id"], 1)  # closer NGO ranks first
        self.assertTrue(0 < res[0]["score"] <= 1)

    def test_insufficient_capacity_is_ineligible(self):  # TC-07
        res = engine.run_matching(LISTING, [make_ngo(1, capacity=10)])
        self.assertFalse(res[0]["eligible"])
        self.assertEqual(res[0]["score"], 0.0)

    def test_wrong_category_is_ineligible(self):
        res = engine.run_matching(LISTING, [make_ngo(1, categories_supported=["groceries"], needs=[])])
        self.assertFalse(res[0]["eligible"])

    def test_outside_radius_is_ineligible(self):
        res = engine.run_matching(LISTING, [make_ngo(1, latitude=12.5, longitude=78.5)])
        self.assertFalse(res[0]["eligible"])

    def test_expired_window_is_ineligible(self):
        res = engine.run_matching(dict(LISTING, available_until=future(-1)), [make_ngo(1)])
        self.assertFalse(res[0]["eligible"])

    def test_high_score_never_overrides_eligibility(self):
        res = engine.run_matching(LISTING, [make_ngo(1, capacity=1), make_ngo(2, capacity=1000, service_radius_km=50)])
        self.assertEqual([r["ngo_id"] for r in res if r["eligible"]], [2])
        self.assertEqual(res[-1]["ngo_id"], 1)

    def test_distance_changes_ranking(self):
        near = make_ngo(1, latitude=11.011, longitude=76.971)
        far = make_ngo(2, latitude=11.08, longitude=77.04)
        self.assertEqual(engine.run_matching(LISTING, [far, near])[0]["ngo_id"], 1)

    def test_urgency_changes_score(self):
        ngo = [make_ngo(1, latitude=11.08, longitude=77.03)]
        relaxed = engine.run_matching(dict(LISTING, available_until=future(12)), ngo)[0]["score"]
        urgent = engine.run_matching(dict(LISTING, available_until=future(1)), ngo)[0]["score"]
        self.assertGreater(relaxed, urgent)

    def test_text_similarity_prefers_related_text(self):
        sims = engine.text_similarities("cooked rice curry", ["cooked rice and curries", "school notebooks pens"])
        self.assertGreater(sims[0], sims[1])

    def test_empty_text_does_not_crash(self):
        self.assertEqual(engine.text_similarities("the and", ["", ""]), [0.0, 0.0])


class AppTests(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.app = create_app({"DATABASE": self.path, "TESTING": True, "CSRF_ENABLED": False})
        self.client = self.app.test_client()

    def tearDown(self):
        os.remove(self.path)

    # helpers
    def register(self, client, email, role, name="Test User", password="Passw0rd!x"):
        return client.post("/register", data=dict(name=name, email=email, role=role, password=password,
                                                  confirm=password), follow_redirects=True)

    def login(self, client, email, password="Passw0rd!x"):
        return client.post("/login", data=dict(email=email, password=password), follow_redirects=True)

    def new_client(self, email, role):
        c = self.app.test_client()
        self.register(c, email, role)
        self.login(c, email)
        return c

    def ngo_client(self, email="ngo@t.test", capacity=200):
        c = self.new_client(email, "ngo")
        c.post("/ngo/profile", data=dict(name="Test NGO", area="Gandhipuram", capacity=capacity,
                                         service_radius_km=15, categories=["prepared_meals"]))
        c.post("/ngo/needs/add", data=dict(food_category="prepared_meals", priority="high",
                                           description="cooked rice meals"))
        return c

    def listing_form(self, **kw):
        d = dict(title="Cooked rice", category="prepared_meals", quantity="40", unit="portions", location="RS Puram",
                 available_until=future(5), description="cooked rice and curry", safety_confirmed="on",
                 submit_action="publish")
        d.update(kw)
        return d

    def db_scalar(self, sql, *params):
        with self.app.app_context():
            return database.get_db().execute(sql, params).fetchone()[0]

    # TC-01 / TC-02
    def test_register_and_duplicate_email(self):
        self.assertIn(b"Account created", self.register(self.client, "a@t.test", "donor").data)
        self.assertIn(b"already registered", self.register(self.client, "A@t.test", "donor").data)

    def test_weak_password_rejected(self):
        r = self.client.post("/register", data=dict(name="X", email="x@t.test", role="donor", password="short",
                                                    confirm="short"))
        self.assertIn(b"at least 8 characters", r.data)

    def test_cannot_register_as_admin(self):
        r = self.register(self.client, "evil@t.test", "admin")
        self.assertIn(b"Choose a valid role", r.data)

    def test_password_is_hashed(self):
        self.register(self.client, "h@t.test", "donor")
        self.assertNotEqual(self.db_scalar("SELECT password_hash FROM users WHERE email='h@t.test'"), "Passw0rd!x")

    # TC-03
    def test_login_redirects_to_role_dashboard(self):
        self.register(self.client, "d@t.test", "donor")
        r = self.client.post("/login", data=dict(email="d@t.test", password="Passw0rd!x"))
        self.assertTrue(r.headers["Location"].endswith("/donor"))
        self.assertIn(b"Invalid email or password", self.login(self.app.test_client(), "d@t.test", "wrong").data)

    # TC-04 / TC-05
    def test_listing_validation(self):
        c = self.new_client("d@t.test", "donor")
        r = c.post("/listings/new", data=self.listing_form(title="", location=""))
        self.assertIn(b"Title is required", r.data)
        r = c.post("/listings/new", data=self.listing_form(quantity="0"))
        self.assertIn(b"Quantity must be a positive number", r.data)
        r = c.post("/listings/new", data=self.listing_form(quantity="-5"))
        self.assertIn(b"Quantity must be a positive number", r.data)
        r = c.post("/listings/new", data=self.listing_form(available_until=future(-2)))
        self.assertIn(b"must be in the future", r.data)
        r = c.post("/listings/new", data=self.listing_form(safety_confirmed=""))
        self.assertIn(b"food-safety declaration", r.data)
        self.assertEqual(self.db_scalar("SELECT COUNT(*) FROM food_listings"), 0)

    # TC-06 / TC-08: full workflow
    def test_full_donation_workflow(self):
        ngo = self.ngo_client()
        donor = self.new_client("d@t.test", "donor")
        r = donor.post("/listings/new", data=self.listing_form())
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.db_scalar("SELECT status FROM food_listings"), "under_review")
        self.assertEqual(self.db_scalar("SELECT COUNT(*) FROM donation_matches WHERE match_status='pending'"), 1)

        self.assertIn(b"Cooked rice", ngo.get("/ngo").data)
        mid = self.db_scalar("SELECT match_id FROM donation_matches")
        ngo.post(f"/matches/{mid}/respond", data=dict(decision="accept"))
        self.assertEqual(self.db_scalar("SELECT status FROM food_listings"), "accepted")
        self.assertIn(b"d@t.test", ngo.get("/listings/1").data)          # contact visible after acceptance

        ngo.post("/listings/1/status", data=dict(action="collect"))
        donor.post("/listings/1/status", data=dict(action="complete"))
        self.assertEqual(self.db_scalar("SELECT status FROM food_listings"), "completed")
        self.assertEqual(self.db_scalar("SELECT COUNT(*) FROM status_history"), 6)

    def test_contact_hidden_before_acceptance(self):
        ngo = self.ngo_client()
        self.new_client("secret.donor@t.test", "donor").post("/listings/new", data=self.listing_form())
        self.assertNotIn(b"secret.donor@t.test", ngo.get("/listings/1").data)

    def test_reject_all_marks_listing_rejected(self):
        ngo = self.ngo_client()
        donor = self.new_client("d@t.test", "donor")
        donor.post("/listings/new", data=self.listing_form())
        ngo.post(f"/matches/{self.db_scalar('SELECT match_id FROM donation_matches')}/respond", data=dict(decision="reject"))
        self.assertEqual(self.db_scalar("SELECT status FROM food_listings"), "rejected")

    def test_ineligible_ngo_receives_no_recommendation(self):
        ngo = self.ngo_client(capacity=5)
        self.new_client("d@t.test", "donor").post("/listings/new", data=self.listing_form())
        self.assertEqual(self.db_scalar("SELECT COUNT(*) FROM donation_matches WHERE match_status='pending'"), 0)
        self.assertEqual(self.db_scalar("SELECT status FROM food_listings"), "available")
        self.assertNotIn(b"Cooked rice", ngo.get("/ngo").data)

    def test_invalid_status_transition_rejected(self):
        donor = self.new_client("d@t.test", "donor")
        donor.post("/listings/new", data=self.listing_form())  # no NGOs -> 'available'
        donor.post("/listings/1/status", data=dict(action="complete"))
        self.assertEqual(self.db_scalar("SELECT status FROM food_listings"), "available")

    def test_other_donor_cannot_view_or_edit(self):
        self.new_client("d@t.test", "donor").post("/listings/new", data=self.listing_form())
        other = self.new_client("o@t.test", "donor")
        self.assertEqual(other.get("/listings/1").status_code, 403)
        self.assertEqual(other.get("/listings/1/edit").status_code, 403)
        self.assertEqual(other.post("/listings/1/status", data=dict(action="cancel")).status_code, 403)

    # TC-09
    def test_admin_route_protected(self):
        self.assertEqual(self.client.get("/admin").status_code, 302)       # anonymous -> login
        donor = self.new_client("d@t.test", "donor")
        self.assertEqual(donor.get("/admin").status_code, 403)
        self.assertEqual(donor.get("/ngo").status_code, 403)

    # TC-10
    def test_simulated_pledge(self):
        c = self.new_client("c@t.test", "contributor")
        c.post("/pledges", data=dict(amount="500", purpose="Elderly care"))
        self.assertEqual(self.db_scalar("SELECT COUNT(*) FROM funding_pledges"), 1)
        self.assertIn("simulated", self.db_scalar("SELECT status FROM funding_pledges"))
        self.assertIn(b"Amount must be a positive number", c.post("/pledges", data=dict(amount="-1", purpose="Elderly care")).data)

    def test_csrf_enforced_when_enabled(self):
        self.app.config["CSRF_ENABLED"] = True
        r = self.client.post("/login", data=dict(email="a@b.c", password="x"))
        self.assertEqual(r.status_code, 400)

    def test_open_redirect_blocked(self):
        self.register(self.client, "d@t.test", "donor")
        r = self.client.post("/login?next=//evil.com", data=dict(email="d@t.test", password="Passw0rd!x"))
        self.assertNotIn("evil.com", r.headers["Location"])


if __name__ == "__main__":
    unittest.main()
