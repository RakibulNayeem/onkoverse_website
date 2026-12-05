from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from exams.models import Profile


@override_settings(EXAM_URL="https://ongkoverse.vercel.app/exam/", LEGACY_HOSTS={"ongkoverseexam.vercel.app", "onkoverseexam.vercel.app", "onneshaexam.vercel.app"},
                   LEGACY_SITE_HOSTS={"onkoverse.vercel.app"}, SITE_URL="https://ongkoverse.vercel.app",
                   ALLOWED_HOSTS=["*"])
class WebsiteTests(TestCase):
    def test_exam_tab_opens_the_exam_site_in_a_new_tab(self):
        r = self.client.get("/", HTTP_HOST="ongkoverse.vercel.app")
        self.assertContains(r, 'href="https://ongkoverse.vercel.app/exam/" target="_blank" rel="noopener" class="exam-tab"')
        self.assertContains(r, "একাডেমিক")

    def test_separate_exam_address_redirects_into_exam_on_the_main_address(self):
        r = self.client.get("/?a=1", HTTP_HOST="ongkoverseexam.vercel.app")
        self.assertEqual((r.status_code, r["Location"]), (302, "https://ongkoverse.vercel.app/exam/?a=1"))
        self.assertEqual(self.client.get("/exam/", HTTP_HOST="ongkoverse.vercel.app").status_code, 200)

    def test_retired_exam_address_redirects_to_the_exam_site(self):
        r = self.client.get("/bank/?q=1", HTTP_HOST="onneshaexam.vercel.app")
        self.assertEqual(r["Location"], "https://ongkoverse.vercel.app/exam/bank/?q=1")

    def test_main_address_is_not_redirected(self):
        self.assertEqual(self.client.get("/", HTTP_HOST="ongkoverse.vercel.app").status_code, 200)

    def test_sign_in_page_wears_the_website_on_the_website_and_the_exam_app_on_the_exam_address(self):
        site = self.client.get("/accounts/login/?next=/", HTTP_HOST="ongkoverse.vercel.app")
        self.assertContains(site, 'class="authcard"')
        self.assertContains(site, 'class="links"')
        self.assertNotContains(site, 'class="side')
        into_exam = self.client.get("/accounts/login/?next=/exam/", HTTP_HOST="ongkoverse.vercel.app")
        self.assertNotContains(into_exam, 'class="links" aria-label="Main"')
        exam = self.client.get("/accounts/login/?next=/exam/", HTTP_HOST="ongkoverse.vercel.app")
        self.assertContains(exam, 'class="authcard"')
        self.assertNotContains(exam, 'aria-label="Main"')
        self.assertEqual(self.client.get("/accounts/signup/", HTTP_HOST="ongkoverse.vercel.app").status_code, 200)
        self.assertEqual(self.client.get("/accounts/password/reset/", HTTP_HOST="ongkoverse.vercel.app").status_code, 200)

    def test_old_onko_addresses_go_to_the_new_ongko_ones(self):
        r = self.client.get("/accounts/login/?next=/", HTTP_HOST="onkoverse.vercel.app")
        self.assertEqual(r["Location"], "https://ongkoverse.vercel.app/accounts/login/?next=/")
        r = self.client.get("/bank/", HTTP_HOST="onkoverseexam.vercel.app")
        self.assertEqual(r["Location"], "https://ongkoverse.vercel.app/exam/bank/")

    def test_website_has_bangla_english_and_day_night_switches(self):
        bn = self.client.get("/", HTTP_HOST="ongkoverse.vercel.app")
        self.assertContains(bn, "কোর্স")
        self.assertContains(bn, 'href="/exam/lang/en/"')
        self.assertContains(bn, "data-theme-toggle")
        self.assertContains(bn, "js/theme.js")
        self.client.cookies["lang"] = "en"
        en = self.client.get("/", HTTP_HOST="ongkoverse.vercel.app")
        self.assertContains(en, "Admission and contact")
        self.assertContains(en, 'href="/exam/lang/bn/"')
        self.assertNotContains(en, "ভর্তি ও যোগাযোগ")


class AcademicPromptTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("stu", "s@example.com", "pw12345678")
        self.client.force_login(self.user)

    def test_prompt_shown_until_details_are_given(self):
        self.assertContains(self.client.get(reverse("web_home")), 'id="acad"')
        self.client.post(reverse("web_academic"), {"level": "hsc", "division": "science", "batch_year": 2027})
        prof = Profile.objects.get(user=self.user)
        self.assertEqual((prof.level, prof.division, prof.batch_year), ("hsc", "science", 2027))
        self.assertNotContains(self.client.get(reverse("web_home")), 'id="acad"')

    def test_saved_values_prefill_and_division_cleared_for_junior_class(self):
        Profile.objects.filter(user=self.user).update(level="c7", batch_year=2030)
        self.assertNotContains(self.client.get(reverse("web_home")), 'id="acad"')
        self.client.post(reverse("web_academic"), {"level": "c8", "division": "science", "batch_year": 2030})
        self.assertEqual(Profile.objects.get(user=self.user).division, "")

    def test_anonymous_sees_no_prompt_and_cannot_post(self):
        self.client.logout()
        self.assertNotContains(self.client.get(reverse("web_home")), 'id="acad"')
        self.assertEqual(self.client.post(reverse("web_academic"), {"level": "hsc"}).status_code, 302)
