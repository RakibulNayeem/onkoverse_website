from django.test import TestCase, override_settings


@override_settings(EXAM_URL="https://ongkoverseexam.vercel.app", LEGACY_HOSTS={"onkoverseexam.vercel.app", "onneshaexam.vercel.app"},
                   LEGACY_SITE_HOSTS={"onkoverse.vercel.app"}, SITE_URL="https://ongkoverse.vercel.app",
                   ALLOWED_HOSTS=["*"])
class WebsiteTests(TestCase):
    def test_exam_tab_opens_the_exam_site_in_a_new_tab(self):
        r = self.client.get("/", HTTP_HOST="ongkoverse.vercel.app")
        self.assertContains(r, 'href="https://ongkoverseexam.vercel.app" target="_blank" rel="noopener" class="exam-tab"')
        self.assertContains(r, "একাডেমিক")

    def test_exam_address_opens_the_exam_app(self):
        r = self.client.get("/?a=1", HTTP_HOST="ongkoverseexam.vercel.app")
        self.assertEqual((r.status_code, r["Location"]), (302, "/exam/?a=1"))
        self.assertEqual(self.client.get("/exam/", HTTP_HOST="ongkoverseexam.vercel.app").status_code, 200)

    def test_retired_exam_address_redirects_to_the_exam_site(self):
        r = self.client.get("/bank/?q=1", HTTP_HOST="onneshaexam.vercel.app")
        self.assertEqual(r["Location"], "https://ongkoverseexam.vercel.app/exam/bank/?q=1")

    def test_main_address_is_not_redirected(self):
        self.assertEqual(self.client.get("/", HTTP_HOST="ongkoverse.vercel.app").status_code, 200)

    def test_sign_in_page_wears_the_website_on_the_website_and_the_exam_app_on_the_exam_address(self):
        site = self.client.get("/accounts/login/?next=/", HTTP_HOST="ongkoverse.vercel.app")
        self.assertContains(site, 'class="authcard"')
        self.assertContains(site, 'class="links"')
        self.assertNotContains(site, 'class="side')
        into_exam = self.client.get("/accounts/login/?next=/exam/", HTTP_HOST="ongkoverse.vercel.app")
        self.assertNotContains(into_exam, 'class="links" aria-label="Main"')
        exam = self.client.get("/accounts/login/", HTTP_HOST="ongkoverseexam.vercel.app")
        self.assertContains(exam, 'class="authcard"')
        self.assertNotContains(exam, 'aria-label="Main"')
        self.assertEqual(self.client.get("/accounts/signup/", HTTP_HOST="ongkoverse.vercel.app").status_code, 200)
        self.assertEqual(self.client.get("/accounts/password/reset/", HTTP_HOST="ongkoverse.vercel.app").status_code, 200)

    def test_old_onko_addresses_go_to_the_new_ongko_ones(self):
        r = self.client.get("/accounts/login/?next=/", HTTP_HOST="onkoverse.vercel.app")
        self.assertEqual(r["Location"], "https://ongkoverse.vercel.app/accounts/login/?next=/")
        r = self.client.get("/bank/", HTTP_HOST="onkoverseexam.vercel.app")
        self.assertEqual(r["Location"], "https://ongkoverseexam.vercel.app/exam/bank/")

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
