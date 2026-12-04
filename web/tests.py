from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings


@override_settings(EXAM_URL="https://onkoverseexam.vercel.app", LEGACY_HOSTS={"onneshaexam.vercel.app"},
                   ALLOWED_HOSTS=["*"])
class WebsiteTests(TestCase):
    def test_exam_tab_opens_the_exam_site_in_a_new_tab(self):
        r = self.client.get("/", HTTP_HOST="onkoverse.vercel.app")
        self.assertContains(r, 'href="/go/exam/" target="_blank" rel="noopener" class="exam-tab"')
        self.assertContains(r, "একাডেমিক")

    def test_exam_address_opens_the_exam_app(self):
        r = self.client.get("/?a=1", HTTP_HOST="onkoverseexam.vercel.app")
        self.assertEqual((r.status_code, r["Location"]), (302, "/exam/?a=1"))
        self.assertEqual(self.client.get("/exam/", HTTP_HOST="onkoverseexam.vercel.app").status_code, 200)

    def test_retired_exam_address_redirects_to_the_exam_site(self):
        r = self.client.get("/bank/?q=1", HTTP_HOST="onneshaexam.vercel.app")
        self.assertEqual(r["Location"], "https://onkoverseexam.vercel.app/exam/bank/?q=1")

    def test_main_address_is_not_redirected(self):
        self.assertEqual(self.client.get("/", HTTP_HOST="onkoverse.vercel.app").status_code, 200)

    def test_exam_tab_hands_a_signed_in_student_to_the_exam_site(self):
        user = get_user_model().objects.create_user("rahim", "rahim@example.com", "pw-123456")
        r = self.client.get("/go/exam/")
        self.assertEqual(r["Location"], "https://onkoverseexam.vercel.app/exam/")  # signed out: no token
        self.client.force_login(user)
        r = self.client.get("/go/exam/")
        self.assertTrue(r["Location"].startswith("https://onkoverseexam.vercel.app/sso/login/?t="))
        token = r["Location"].split("?t=")[1]
        exam = self.client_class()
        r = exam.get("/sso/login/?t=" + token, HTTP_HOST="onkoverseexam.vercel.app")
        self.assertEqual(r["Location"], "/exam/")
        self.assertEqual(int(exam.session["_auth_user_id"]), user.pk)

    def test_bad_or_expired_token_does_not_sign_in(self):
        user = get_user_model().objects.create_user("rahim", "rahim@example.com", "pw-123456")
        from django.core import signing
        old = signing.dumps(user.pk, salt="web.sso")
        for t in ("junk", old + "x", signing.dumps(user.pk, salt="other")):
            c = self.client_class()
            c.get("/sso/login/?t=" + t, HTTP_HOST="onkoverseexam.vercel.app")
            self.assertNotIn("_auth_user_id", c.session)
        import time
        from unittest import mock
        c = self.client_class()
        with mock.patch("time.time", return_value=time.time() + 60):
            c.get("/sso/login/?t=" + old, HTTP_HOST="onkoverseexam.vercel.app")
        self.assertNotIn("_auth_user_id", c.session)
