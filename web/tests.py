from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from exams.models import Profile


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


class ExamAddressTests(TestCase):
    def test_exam_link_points_inside_the_site(self):
        self.assertContains(self.client.get(reverse("web_home")), 'href="https://ongkoverse.vercel.app/exam/"')

    def test_separate_exam_host_redirects_to_exam_on_the_site(self):
        r = self.client.get("/", HTTP_HOST="ongkoverseexam.vercel.app")
        self.assertRedirects(r, "https://ongkoverse.vercel.app/exam/", fetch_redirect_response=False)
        r = self.client.get("/exam/practice/?x=1", HTTP_HOST="ongkoverseexam.vercel.app")
        self.assertRedirects(r, "https://ongkoverse.vercel.app/exam/practice/?x=1", fetch_redirect_response=False)

    def test_site_root_is_not_redirected(self):
        self.assertEqual(self.client.get("/").status_code, 200)
