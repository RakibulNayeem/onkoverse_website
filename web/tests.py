from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse


@override_settings(SITE_URL="https://onkoverse.vercel.app",
                   LEGACY_HOSTS={"onkoverseexam.vercel.app", "onneshaexam.vercel.app"}, ALLOWED_HOSTS=["*"])
class WebsiteTests(TestCase):
    def test_home_is_the_website_and_exam_lives_under_exam(self):
        self.assertEqual(reverse("web_home"), "/")
        self.assertEqual(reverse("exam_home"), "/exam/")
        r = self.client.get("/")
        self.assertContains(r, "একাডেমিক")
        self.assertContains(r, 'href="/exam/"')
        self.assertContains(r, "/accounts/login/?next=/")
        self.assertEqual(self.client.get("/exam/").status_code, 200)

    def test_one_login_for_both(self):
        user = get_user_model().objects.create_user("rahim", "rahim@example.com", "pw-123456")
        self.client.force_login(user)
        r = self.client.get("/")
        self.assertContains(r, "স্বাগতম, rahim")
        self.assertContains(r, reverse("account_logout"))
        self.assertNotContains(r, "/accounts/login/?next=/")
        self.assertEqual(self.client.get(reverse("exam_dashboard")).status_code, 200)

    def test_old_exam_addresses_redirect_to_the_same_exam_page(self):
        for host in ("onkoverseexam.vercel.app", "onneshaexam.vercel.app"):
            r = self.client.get("/bank/?q=1", HTTP_HOST=host)
            self.assertEqual(r.status_code, 301)
            self.assertEqual(r["Location"], "https://onkoverse.vercel.app/exam/bank/?q=1")
            self.assertEqual(self.client.get("/", HTTP_HOST=host)["Location"], "https://onkoverse.vercel.app/exam/")
            self.assertEqual(self.client.get("/accounts/login/", HTTP_HOST=host)["Location"],
                             "https://onkoverse.vercel.app/accounts/login/")

    def test_main_address_is_not_redirected(self):
        self.assertEqual(self.client.get("/", HTTP_HOST="onkoverse.vercel.app").status_code, 200)
