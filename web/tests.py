from django.test import TestCase, override_settings


@override_settings(EXAM_URL="https://onkoverseexam.vercel.app", LEGACY_HOSTS={"onneshaexam.vercel.app"},
                   ALLOWED_HOSTS=["*"])
class WebsiteTests(TestCase):
    def test_exam_tab_opens_the_exam_site_in_a_new_tab(self):
        r = self.client.get("/", HTTP_HOST="onkoverse.vercel.app")
        self.assertContains(r, 'href="https://onkoverseexam.vercel.app" target="_blank" rel="noopener" class="exam-tab"')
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
