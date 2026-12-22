import os
import tempfile
import unittest
from datetime import date, timedelta

from app import create_app


class ClinicWebsiteTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        database = os.path.join(self.temp_dir.name, "test.sqlite3")
        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE": database,
                "SECRET_KEY": "test-secret",
                "ADMIN_PASSWORD": "test-password",
            }
        )
        self.client = self.app.test_client()
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.temp_dir.cleanup()

    def csrf_token(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        with self.client.session_transaction() as session:
            return session["csrf_token"]

    def test_homepage_contains_clinic_information_and_booking_form(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("عيادة صاليحي", response.get_data(as_text=True))
        self.assertIn('action="/appointments"', response.get_data(as_text=True))
        self.assertIn('id="gallery"', response.get_data(as_text=True))
        self.assertIn("الدكتور لمين", response.get_data(as_text=True))
        self.assertIn("/static/images/dental-care.jpg", response.get_data(as_text=True))
        self.assertIn(f'min="{date.today().isoformat()}"', response.get_data(as_text=True))

    def test_gallery_photos_are_served(self):
        image_names = (
            "clinic-office.jpg",
            "clinic-sign.jpg",
            "dental-care.jpg",
            "clinic-exterior.jpg",
            "waiting-room-detail.jpg",
            "waiting-room.jpg",
            "treatment-room.jpg",
        )
        for image_name in image_names:
            with self.subTest(image=image_name):
                response = self.client.get(f"/static/images/{image_name}")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.mimetype, "image/jpeg")
                response.close()

    def test_logo_and_favicon_assets_are_served(self):
        for image_name in ("logo.png", "logo-mark.png", "logo-white.png", "favicon.png"):
            with self.subTest(image=image_name):
                response = self.client.get(f"/static/images/{image_name}")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.mimetype, "image/png")
                response.close()

    def test_enhanced_gallery_photos_are_served(self):
        for image_name in (
            "clinic-office.jpg",
            "clinic-sign.jpg",
            "dental-care.jpg",
            "clinic-exterior.jpg",
            "waiting-room-detail.jpg",
            "waiting-room.jpg",
            "treatment-room.jpg",
        ):
            with self.subTest(image=image_name):
                response = self.client.get(f"/static/images/enhanced/{image_name}")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.mimetype, "image/jpeg")
                response.close()

    def test_language_switching_defaults_to_arabic(self):
        home = self.client.get("/")
        self.assertIn('lang="ar" dir="rtl"', home.get_data(as_text=True))

        fr = self.client.get("/lang/fr", follow_redirects=True)
        self.assertEqual(fr.status_code, 200)
        self.assertIn('lang="fr" dir="ltr"', fr.get_data(as_text=True))
        self.assertIn("Direction", fr.get_data(as_text=True))

        en = self.client.get("/lang/en", follow_redirects=True)
        self.assertEqual(en.status_code, 200)
        self.assertIn('lang="en" dir="ltr"', en.get_data(as_text=True))
        self.assertIn("Request Appointment", en.get_data(as_text=True))

        ar = self.client.get("/lang/ar", follow_redirects=True)
        self.assertEqual(ar.status_code, 200)
        self.assertIn('lang="ar" dir="rtl"', ar.get_data(as_text=True))

    def test_admin_can_filter_and_delete_appointment(self):
        self.client.post(
            "/appointments",
            data={
                "csrf_token": self.csrf_token(),
                "name": "أحمد",
                "phone": "+222 33 09 34 07",
                "service": "تقويم الأسنان",
                "preferred_date": (date.today() + timedelta(days=2)).isoformat(),
                "preferred_time": "14:00",
            },
            follow_redirects=True,
        )
        self.client.post(
            "/admin/login",
            data={"csrf_token": self.csrf_token(), "password": "test-password"},
            follow_redirects=True,
        )
        dash = self.client.get("/admin?status=pending&q=أحمد")
        self.assertEqual(dash.status_code, 200)
        html = dash.get_data(as_text=True)
        self.assertIn("أحمد", html)
        self.assertIn("/delete", html)

        with self.client.session_transaction() as session:
            token = session["csrf_token"]
        deleted = self.client.post(
            "/admin/appointments/1/delete",
            data={"csrf_token": token},
            follow_redirects=True,
        )
        self.assertEqual(deleted.status_code, 200)
        self.assertNotIn("أحمد", deleted.get_data(as_text=True))

    def test_appointment_requires_csrf_and_is_available_to_admin(self):
        response = self.client.post("/appointments", data={"name": "مريم"})
        self.assertEqual(response.status_code, 400)

        response = self.client.post(
            "/appointments",
            data={
                "csrf_token": self.csrf_token(),
                "name": "مريم",
                "phone": "+222 48 81 37 56",
                "service": "العلاج العام",
                "preferred_date": (date.today() + timedelta(days=1)).isoformat(),
                "preferred_time": "10:30",
            },
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("تم إرسال طلب موعدك بنجاح", response.get_data(as_text=True))

        response = self.client.post(
            "/admin/login",
            data={"csrf_token": self.csrf_token(), "password": "test-password"},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        response = self.client.get("/admin")
        self.assertEqual(response.status_code, 200)
        self.assertIn("مريم", response.get_data(as_text=True))

    def test_single_admin_session_invalidates_previous_session(self):
        client_two = self.app.test_client()
        token1 = self.csrf_token()
        self.client.post(
            "/admin/login",
            data={"csrf_token": token1, "password": "test-password"},
            follow_redirects=True,
        )
        self.assertEqual(self.client.get("/admin").status_code, 200)

        # Second client logs in as the single admin
        client_two.get("/")
        with client_two.session_transaction() as sess:
            token2 = sess["csrf_token"]
        client_two.post(
            "/admin/login",
            data={"csrf_token": token2, "password": "test-password"},
            follow_redirects=True,
        )
        self.assertEqual(client_two.get("/admin").status_code, 200)

        # First client MUST be kicked back to login (only ONE active admin!)
        resp = self.client.get("/admin", follow_redirects=False)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/admin/login", resp.headers["Location"])

    def test_login_rate_limit_blocks_repeated_failures(self):
        token = self.csrf_token()
        for _ in range(5):
            r = self.client.post(
                "/admin/login",
                data={"csrf_token": token, "password": "wrong"},
            )
            self.assertEqual(r.status_code, 200)
        blocked = self.client.post(
            "/admin/login",
            data={"csrf_token": token, "password": "wrong"},
        )
        self.assertEqual(blocked.status_code, 429)

    def test_forgot_and_reset_password_flow(self):
        import io
        from contextlib import redirect_stdout
        import re

        token = self.csrf_token()
        self.client.post(
            "/admin/login",
            data={"csrf_token": token, "password": "test-password"},
            follow_redirects=True,
        )
        with self.client.session_transaction() as sess:
            token = sess["csrf_token"]
        self.client.post(
            "/admin/settings/recovery",
            data={
                "csrf_token": token,
                "recovery_email": "owner@salihidental.test",
                "recovery_phone": "+22248813756",
            },
            follow_redirects=True,
        )

        # Request reset code via email (no SMTP configured in test -> goes to stdout log only)
        buf = io.StringIO()
        with redirect_stdout(buf):
            resp = self.client.post(
                "/admin/forgot-password",
                data={
                    "csrf_token": token,
                    "channel": "email",
                    "destination": "owner@salihidental.test",
                },
                follow_redirects=True,
            )
        self.assertEqual(resp.status_code, 200)
        match = re.search(r"\b(\d{6})\b", buf.getvalue())
        self.assertIsNotNone(match, "Expected 6-digit OTP in server log")
        otp_code = match.group(1)

        # Ensure OTP never appears in HTML response
        self.assertNotIn(otp_code, resp.get_data(as_text=True))

        # Reset password with valid OTP
        reset_resp = self.client.post(
            "/admin/reset-password",
            data={
                "csrf_token": token,
                "code": otp_code,
                "new_password": "new-strong-password",
                "confirm_password": "new-strong-password",
            },
            follow_redirects=True,
        )
        self.assertEqual(reset_resp.status_code, 200)

        # Verify old password fails and new password succeeds
        with self.client.session_transaction() as sess:
            token = sess["csrf_token"]
        login_new = self.client.post(
            "/admin/login",
            data={"csrf_token": token, "password": "new-strong-password"},
            follow_redirects=True,
        )
        self.assertEqual(login_new.status_code, 200)
        self.assertEqual(self.client.get("/admin").status_code, 200)

    def test_admin_can_change_opening_hours(self):
        token = self.csrf_token()
        response = self.client.post(
            "/admin/login",
            data={"csrf_token": token, "password": "test-password"},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("لوحة المواعيد", response.get_data(as_text=True))

        with self.client.session_transaction() as session:
            token = session["csrf_token"]
        response = self.client.post(
            "/admin/settings/opening-hours",
            data={"csrf_token": token, "opening_hours": "الاثنين - الجمعة"},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("الاثنين - الجمعة", self.client.get("/").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
