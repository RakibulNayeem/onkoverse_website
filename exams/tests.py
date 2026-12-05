from pathlib import Path
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from django.urls import reverse

from .models import Chapter, Exam, Profile, Question, Source, Subject, Track

User = get_user_model()


def mcq(subject, n, chapter=None, source=None, correct="b", status="approved"):
    return Question.objects.create(
        subject=subject, chapter=chapter, source=source, qtype="mcq", text=f"Q{n}",
        option_a="1", option_b="2", option_c="3", option_d="4", correct=correct, status=status)


class ExamFlow(TestCase):
    def setUp(self):
        self.track = Track.objects.create(name="Admission", slug="adm", kind="admission")
        self.subj = Subject.objects.create(track=self.track, name="Physics")
        self.ch = Chapter.objects.create(subject=self.subj, name="Motion")
        self.src = Source.objects.create(name="DU 2023")
        for i in range(6):
            mcq(self.subj, i, self.ch, self.src)
        mcq(self.subj, 99, status="draft")  # must never reach students
        self.user = User.objects.create_user("stu", "s@x.com", "pw12345!")

    def test_pages_render(self):
        for name in ("exam_home", "exam_leaderboard", "account_login", "account_signup"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        r = self.client.get(reverse("exam_practice"))  # no selection -> start at the subject list
        self.assertRedirects(r, reverse("exam_build") + "?mode=quick", fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse("exam_subject", args=[self.subj.id])).status_code, 200)
        self.assertEqual(self.client.get(reverse("exam_bank")).status_code, 200)   # the bank is open to browse
        url = reverse("exam_practice") + f"?subject={self.subj.id}"
        r = self.client.get(url)                       # but practising needs an account, then comes back
        self.assertIn(reverse("account_login"), r["Location"])
        self.assertIn("next=", r["Location"])
        self.client.force_login(self.user)
        r = self.client.get(url)
        self.assertContains(r, "Q0")
        self.assertNotContains(r, "Q99")  # drafts never shown

    def test_full_exam_cycle(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse("exam_build") + f"?subject={self.subj.id}").status_code, 200)
        r = self.client.post(reverse("exam_build"), {
            "subjects": [self.subj.id], "count": 10, "source": self.src.id})
        exam = Exam.objects.get()
        self.assertRedirects(r, reverse("exam_take", args=[exam.pk]))
        self.assertEqual(exam.items.count(), 6)  # shortened, draft excluded
        self.assertEqual(exam.negative, 0.25)
        self.assertEqual(self.client.get(reverse("exam_take", args=[exam.pk])).status_code, 200)
        ids = list(exam.items.values_list("question_id", flat=True))
        self.client.post(reverse("exam_take", args=[exam.pk]), {
            f"q{ids[0]}": "b", f"q{ids[1]}": "b", f"q{ids[2]}": "a"})
        exam.refresh_from_db()
        self.assertEqual((exam.correct, exam.wrong, exam.skipped), (2, 1, 3))
        self.assertAlmostEqual(exam.score, 1.75)
        self.assertEqual(self.client.get(reverse("exam_result", args=[exam.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("exam_dashboard")).status_code, 200)

    def test_reserved_questions_stay_out_of_the_bank_but_reach_exams(self):
        held = Source.objects.create(name="Model Test 1", kind="other")
        r = mcq(self.subj, 500, source=held)
        r.reserved = True
        r.save()
        self.client.force_login(self.user)
        page = self.client.get(reverse("exam_practice") + f"?subject={self.subj.id}")
        self.assertNotContains(page, "Q500")                       # not in practice
        self.assertNotContains(self.client.get(reverse("exam_bank")), "Model Test 1")
        self.assertNotContains(self.client.get(reverse("exam_subject", args=[self.subj.id])), "Model Test 1")
        self.client.post(reverse("exam_build"), {"subjects": [self.subj.id], "count": 50})
        self.assertIn(r.pk, Exam.objects.get().items.values_list("question_id", flat=True))  # every student

    def test_other_students_exam_is_private(self):
        exam = Exam.objects.create(user=self.user, title="t", duration_minutes=5)
        other = User.objects.create_user("o", "o@x.com", "pw12345!")
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("exam_take", args=[exam.pk])).status_code, 404)

    def test_hub_is_public_but_starting_a_test_needs_login(self):
        self.assertEqual(self.client.get(reverse("exam_build")).status_code, 200)
        r = self.client.post(reverse("exam_build"), {"subjects": [self.subj.id], "count": 10})
        self.assertIn(reverse("account_login"), r["Location"])
        self.assertEqual(Exam.objects.count(), 0)

    def test_incomplete_question_cannot_be_approved(self):
        q = Question(subject=self.subj, text="x", qtype="mcq", status="approved")
        self.assertTrue(q.problems())


class FreeQuestionLimit(TestCase):
    """Free students practise a fixed 100 questions per subject and type, spread over the chapters;
    Premium (and staff) see them all."""
    def setUp(self):
        t = Track.objects.create(name="T", slug="t")
        self.subj = Subject.objects.create(track=t, name="S")
        chs = [Chapter.objects.create(subject=self.subj, name=f"c{i}") for i in range(3)]
        for i in range(150):
            mcq(self.subj, i, chs[i % 3] if i < 120 else chs[0])
        self.user = User.objects.create_user("f", "f@x.com", "pw12345!")
        self.url = reverse("exam_practice") + f"?subject={self.subj.id}"

    def test_free_sees_100_from_every_chapter_and_the_rest_is_locked(self):
        from . import plans
        self.client.force_login(self.user)
        r = self.client.get(self.url)
        self.assertEqual(r.context["page"].paginator.count, 100)
        self.assertEqual(r.context["locked"], 50)
        self.assertContains(r, 'class="paper lockbar"')
        free = plans.free_question_ids([self.subj.id])
        per = {c: Question.objects.filter(pk__in=free, chapter__name=c).count() for c in ("c0", "c1", "c2")}
        self.assertTrue(all(n >= 33 for n in per.values()), per)       # every chapter gets its share
        self.assertEqual(free, plans.free_question_ids([self.subj.id]))  # the same set on every page

    def test_staff_see_every_question(self):
        self.user.is_staff = True
        self.user.save()
        self.client.force_login(self.user)
        r = self.client.get(self.url)
        self.assertEqual(r.context["page"].paginator.count, 150)
        self.assertEqual(r.context["locked"], 0)


class MixedSelection(TestCase):
    """A subject with ticked chapters is limited to them; one without is taken whole."""
    def setUp(self):
        t = Track.objects.create(name="T", slug="t")
        self.a = Subject.objects.create(track=t, name="A")
        self.b = Subject.objects.create(track=t, name="B")
        self.a1 = Chapter.objects.create(subject=self.a, name="a1")
        self.a2 = Chapter.objects.create(subject=self.a, name="a2")
        mcq(self.a, 1, self.a1); mcq(self.a, 2, self.a2); mcq(self.b, 3); mcq(self.b, 4)

    def test_practice_scope(self):
        url = reverse("exam_practice")
        self.client.force_login(User.objects.create_user("m", "m@x.com", "pw12345!"))
        r = self.client.get(url, {"subject": [self.a.id, self.b.id], "chapter": [self.a1.id]})
        texts = {q.text for q in r.context["page"]}
        self.assertEqual(texts, {"Q1", "Q3", "Q4"})  # A limited to a1, B whole


class Roles(TestCase):
    """Teacher writes (own, drafts only) -> Moderator approves -> Admin manages users -> Superuser owns."""
    def setUp(self):
        from django.contrib.auth.models import Group
        t = Track.objects.create(name="T", slug="t")
        self.subj = Subject.objects.create(track=t, name="S")

        def staff(name, group=None, **kw):
            u = User.objects.create_user(name, f"{name}@x.com", "pw12345!", is_staff=True, **kw)
            if group:
                u.groups.add(Group.objects.get(name=group))
            return u
        self.teacher, self.teacher2 = staff("teach", "Teacher"), staff("teach2", "Teacher")
        self.mod, self.admin_u = staff("mod", "Moderator"), staff("adm", "Admin")
        self.owner = User.objects.create_superuser("boss", "b@x.com", "pw12345!")
        self.q1 = mcq(self.subj, 1, status="draft"); self.q1.author = self.teacher; self.q1.save()
        self.q2 = mcq(self.subj, 2, status="draft"); self.q2.author = self.teacher2; self.q2.save()

    def test_teacher_sees_only_own_questions(self):
        self.client.force_login(self.teacher)
        r = self.client.get("/django-admin/exams/question/")
        self.assertEqual({q.pk for q in r.context["cl"].queryset}, {self.q1.pk})
        self.assertEqual(self.client.get(f"/django-admin/exams/question/{self.q2.pk}/change/").status_code, 302)  # not theirs

    def test_teacher_cannot_publish(self):
        self.client.force_login(self.teacher)
        data = {"subject": self.subj.pk, "qtype": "mcq", "text": "New?", "option_a": "1", "option_b": "2",
                "option_c": "3", "option_d": "4", "correct": "a", "explanation": "", "parts": "[]", "status": "approved"}
        self.client.post("/django-admin/exams/question/add/", data)
        q = Question.objects.get(text="New?")
        self.assertEqual((q.status, q.author_id), ("draft", self.teacher.pk))

    def test_moderator_sees_all_and_can_approve(self):
        self.client.force_login(self.mod)
        r = self.client.get("/django-admin/exams/question/")
        self.assertEqual(r.context["cl"].queryset.count(), 2)
        self.client.post("/django-admin/exams/question/", {"action": "approve", "_selected_action": [self.q1.pk]})
        self.q1.refresh_from_db()
        self.assertEqual(self.q1.status, "approved")

    def test_teacher_cannot_run_approve_action(self):
        self.client.force_login(self.teacher)
        self.client.post("/django-admin/exams/question/", {"action": "approve", "_selected_action": [self.q1.pk]})
        self.q1.refresh_from_db()
        self.assertEqual(self.q1.status, "draft")

    def test_admin_cannot_see_or_create_superusers(self):
        self.client.force_login(self.admin_u)
        r = self.client.get("/django-admin/auth/user/")
        names = {u.username for u in r.context["cl"].queryset}
        self.assertNotIn("boss", names); self.assertNotIn("adm", names)
        self.assertEqual(self.client.get(f"/django-admin/auth/user/{self.owner.pk}/change/").status_code, 302)

    def test_student_cannot_enter_panel(self):
        s = User.objects.create_user("stu9", "s9@x.com", "pw12345!")
        self.client.force_login(s)
        self.assertEqual(self.client.get("/django-admin/").status_code, 302)

    def test_profile_page_saves(self):
        s = User.objects.create_user("stu8", "s8@x.com", "pw12345!")
        self.client.force_login(s)
        self.assertEqual(self.client.get(reverse("exam_profile")).status_code, 200)
        self.client.post(reverse("exam_profile"), {"username": "stu8", "first_name": "রাকিব", "last_name": "", "phone": "017", "institution": "X", "target": ""})
        s.refresh_from_db()
        self.assertEqual((s.first_name, s.profile.phone), ("রাকিব", "017"))


class Notifications(TestCase):
    """Reminders are derived: they stay until the thing they point at is done."""
    def setUp(self):
        self.user = User.objects.create_user("nn", "nn@x.com", "pw12345!")
        self.client.force_login(self.user)
        self.exam = Exam.objects.create(user=self.user, title="Open test", duration_minutes=5)

    def notes(self):
        return self.client.get(reverse("exam_home")).context["hud"]["notes"]

    def test_unfinished_test_stays_until_it_is_finished(self):
        self.assertEqual(len(self.notes()), 1)
        self.assertEqual(len(self.notes()), 1)           # opening the list does not dismiss it
        self.exam.submit({})
        self.assertEqual(self.notes(), [])


class UniversityList(TestCase):
    def test_universities_are_grouped_by_letter_in_order_and_boards_are_separate(self):
        for n in ("খুলনা বিশ্ববিদ্যালয়", "ঢাকা বিশ্ববিদ্যালয়", "কুমিল্লা বিশ্ববিদ্যালয়", "ক্যাম্পাস টেস্ট"):
            Source.objects.create(name=n, kind="university")
        Source.objects.create(name="ঢাকা বোর্ড", kind="board")
        r = self.client.get(reverse("exam_bank") + "?tab=institution")
        groups = r.context["uni_groups"]
        self.assertEqual([g for g, _ in groups], sorted({n[:1] for n in ("খুলনা", "ঢাকা", "কুমিল্লা", "ক্যাম্পাস")}))
        self.assertEqual([s.name for s in dict(groups)["ক"]], sorted(["কুমিল্লা বিশ্ববিদ্যালয়", "ক্যাম্পাস টেস্ট"]))
        self.assertEqual(r.context["other_groups"], [])            # boards now have their own tab
        self.assertEqual(len(r.context["board_groups"]), 1)


class ImportBank(TestCase):
    """The transcribed-book loader: files questions by board+year, skips bad ones, and never duplicates."""
    def make(self, tmp):
        p = Path(tmp) / "c.txt"
        p.write_text("@track ssc এসএসসি academic\n@subject পদার্থবিজ্ঞান\n@chapter 1 ভৌত রাশি\n"
                     "1 || ঢা. বো.'২৩; ব. বো.'২২ || b || প্রশ্ন এক? || ক || খ || গ || ঘ\n"
                     "2 || সম্ভাব্য প্রশ্ন || c || প্রশ্ন দুই? ¶ (i) এ ¶ (ii) বি || এ || বি || সি || ডি\n"
                     "3 || ঢা. বো.'২৪ || x || ভুল প্রশ্ন? || ক || খ || গ || ঘ\n"
                     "4 || সি. বো.'২৩ || a || প্রশ্ন এক? || অন্য || খ || গ || ঘ\n", encoding="utf-8")
        return str(p)

    def test_import_files_by_board_year_and_is_idempotent(self):
        import tempfile
        from django.core.management import call_command
        with tempfile.TemporaryDirectory() as tmp:
            f = self.make(tmp)
            call_command("import_bank", f, verbosity=0); call_command("import_bank", f, verbosity=0)
        self.assertEqual(Question.objects.count(), 3)            # re-run did not duplicate; Q3 skipped; Q4 shares Q1's stem but is its own question
        q1 = Question.objects.get(text="প্রশ্ন এক?", option_a="ক")
        self.assertEqual((q1.source.name, q1.source.year, q1.source.kind), ("ঢাকা বোর্ড ২০২৩", 2023, "board"))
        self.assertEqual((q1.correct, q1.status, q1.refs), ("b", "approved", "ঢা. বো.'২৩; ব. বো.'২২"))
        q2 = Question.objects.get(text__startswith="প্রশ্ন দুই?")
        self.assertIn("\n(i) এ\n", q2.text)                      # ¶ became real line breaks
        self.assertEqual(q2.source.kind, "other")


class LanguageAndAuth(TestCase):
    def test_default_is_bangla_and_switch_sets_a_cookie(self):
        r = self.client.get(reverse("exam_home"))
        self.assertContains(r, 'lang="bn"'); self.assertContains(r, "পরীক্ষার হলের মতো")
        r = self.client.get(reverse("exam_lang", args=["en"]), HTTP_REFERER="http://testserver/bank/")
        self.assertRedirects(r, "http://testserver/bank/", fetch_redirect_response=False)
        self.assertEqual(r.cookies["lang"].value, "en")

    def test_english_interface_translates_text_and_numerals_but_not_content(self):
        t = Track.objects.create(name="এসএসসি", slug="ssc2"); s = Subject.objects.create(track=t, name="পদার্থবিজ্ঞান")
        mcq(s, 1)
        self.client.cookies["lang"] = "en"
        r = self.client.get(reverse("exam_home"))
        self.assertContains(r, 'lang="en"'); self.assertContains(r, "Prepare the way the exam hall feels")
        self.assertContains(r, "পদার্থবিজ্ঞান")                      # subject names are content, left as written
        r = self.client.get(reverse("exam_bank"))
        self.assertContains(r, "Question bank"); self.assertNotContains(r, "প্রশ্নব্যাংক</h1>")
        self.client.cookies["lang"] = "bn"
        self.assertContains(self.client.get(reverse("exam_home")), "পরীক্ষার হলের মতো")

    def test_bogus_language_cookie_falls_back_to_bangla(self):
        self.client.cookies["lang"] = "xx"
        self.assertContains(self.client.get(reverse("exam_home")), 'lang="bn"')

    def test_sign_in_and_sign_up_pages_use_the_branded_layout_and_work(self):
        for name in ("account_login", "account_signup"):
            self.assertContains(self.client.get(reverse(name)), "authcard")
        r = self.client.post(reverse("account_signup"), {"email": "new@x.com", "password1": "Str0ng-pass-91", "password2": "Str0ng-pass-91"})
        self.assertEqual(r.status_code, 302)
        u = User.objects.get(email="new@x.com")
        self.assertTrue(hasattr(u, "profile"))                      # profile created on sign-up
        self.client.logout()
        r = self.client.post(reverse("account_login"), {"login": "new@x.com", "password": "Str0ng-pass-91"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.client.get(reverse("exam_profile")).status_code, 200)


class SeedUniversities(TestCase):
    def test_seed_is_idempotent_and_every_logo_file_exists(self):
        from pathlib import Path
        from django.conf import settings
        from django.core.management import call_command
        from exams.management.commands.seed_universities import LOGOS, UNIVERSITIES
        call_command("seed_universities", verbosity=0); call_command("seed_universities", verbosity=0)
        self.assertEqual(Source.objects.filter(kind="university").count(), len(set(UNIVERSITIES)))
        self.assertTrue(set(LOGOS) <= set(UNIVERSITIES))
        for f in LOGOS.values():
            self.assertTrue((Path(settings.BASE_DIR) / "static" / "img" / "logos" / f).exists(), f)


class StaticCacheBusting(TestCase):
    def test_css_and_js_urls_carry_a_content_hash(self):
        import re
        html = self.client.get(reverse("exam_home")).content.decode()
        self.assertRegex(html, r'/static/css/site\.css\?v=[0-9a-f]{10}')
        self.assertRegex(html, r'/static/js/theme\.js\?v=[0-9a-f]{10}')


class SignInWithUsername(TestCase):
    def test_staff_without_an_email_can_sign_in_with_their_username_and_students_with_their_email(self):
        User.objects.create_user("onnesha_admin_rakib", "", "Str0ng-pass-91", is_staff=True)
        r = self.client.post(reverse("account_login"), {"login": "onnesha_admin_rakib", "password": "Str0ng-pass-91"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.client.get(reverse("exam_profile")).status_code, 200)
        self.client.logout()
        User.objects.create_user("stu77", "stu77@x.com", "Str0ng-pass-91")
        r = self.client.post(reverse("account_login"), {"login": "stu77@x.com", "password": "Str0ng-pass-91"})
        self.assertEqual(r.status_code, 302)
        self.client.logout()
        r = self.client.post(reverse("account_login"), {"login": "onnesha_admin_rakib", "password": "wrong-password"})
        self.assertEqual(r.status_code, 200)                                # wrong password is still refused


class ImportCQ(TestCase):
    def test_transcribed_cq_files_import_with_ordered_parts_and_are_idempotent(self):
        from pathlib import Path
        from django.core.management import call_command
        files = sorted(str(p) for p in Path("exams/data/ssc_physics").glob("cq*.txt"))
        call_command("import_cq", *files, verbosity=0)
        n = Question.objects.filter(qtype="cq").count()
        call_command("import_cq", *files, verbosity=0)
        self.assertEqual(Question.objects.filter(qtype="cq").count(), n)
        self.assertGreaterEqual(n, 30)
        for q in Question.objects.filter(qtype="cq"):
            self.assertEqual(q.status, "approved")
            self.assertEqual([p["marks"] for p in q.parts], [1, 2, 3, 4])
            self.assertEqual(q.problems(), [])
        subj = Question.objects.filter(qtype="cq").first().subject_id
        self.client.force_login(User.objects.create_user("c", "c@x.com", "pw12345!"))
        page = self.client.get(reverse("exam_practice") + f"?subject={subj}&type=cq")
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context["page"].paginator.count, n)           # CQs now list inside practice


class ShortQuestions(TestCase):
    def test_sq_files_import_idempotently_and_held_back_ones_stay_off_the_cq_page(self):
        from django.core.management import call_command
        data = Path(__file__).parent / "data" / "ssc_math"
        call_command("import_sq", str(data / "sq02.txt"), str(data / "mt01_sq.txt"), stdout=__import__("io").StringIO())
        call_command("import_sq", str(data / "sq02.txt"), stdout=__import__("io").StringIO())      # re-run: no duplicates
        self.assertEqual(Question.objects.filter(qtype="sq", reserved=False).count(), 10)
        self.assertEqual(Question.objects.filter(qtype="sq", reserved=True).count(), 15)
        self.client.force_login(User.objects.create_user("q", "q@x.com", "pw12345!"))
        page = self.client.get(reverse("exam_practice") + f"?subject={Question.objects.filter(qtype='sq').first().subject_id}&type=sq")
        self.assertContains(page, "উপসেট বলতে কী বুঝ?")                  # a bank SQ shows with its solution
        self.assertNotContains(page, "ক্রমিক সমানুপাতী বলতে কী বুঝ?")     # a model-test SQ never does
        self.assertEqual(self.client.get(reverse("exam_cq") + "?type=cq").status_code, 302)    # old page redirects to practice


class ChemistryData(TestCase):
    def test_chemistry_files_import_cleanly_and_model_tests_stay_held_back(self):
        from django.core.management import call_command
        data = Path(__file__).parent / "data" / "ssc_chemistry"
        out = __import__("io").StringIO()
        banks = [str(p) for p in sorted(data.glob("ch[0-9][0-9].txt"))] + [str(p) for p in sorted(data.glob("ch*_pt_mcq.txt"))] + [str(p) for p in sorted(data.glob("mt*_mcq.txt"))]
        call_command("import_bank", *banks, stdout=out, stderr=out)
        call_command("import_cq", *[str(p) for p in sorted(data.glob("mt*_cq.txt"))], stdout=out)
        call_command("import_sq", *[str(p) for p in sorted(data.glob("mt*_sq.txt"))], stdout=out)
        call_command("import_sq", *[str(p) for p in sorted(data.glob("ch*_sq.txt"))], stdout=out)
        call_command("import_bank", *banks, stdout=out, stderr=out)               # re-run: no duplicates
        chem = Question.objects.filter(subject__name="রসায়ন")
        self.assertEqual(chem.filter(qtype="mcq", reserved=False).count(), 770 + 143)   # 773 bank + 143 practice-test MCQs; 3 board repeats collapse
        self.assertEqual(chem.filter(reserved=True).count(), 45 + 14 + 14)       # model-test MCQ + CQ + SQ
        self.assertEqual(chem.filter(qtype="sq", reserved=False).count(), 251)    # written questions plus practice-test short questions
        self.assertEqual(chem.filter(qtype="mcq", reserved=False).values("chapter").distinct().count(), 6)
        for q in chem.filter(qtype="mcq"):
            self.assertIn(q.correct, "abcd")
            self.assertTrue(all([q.option_a, q.option_b, q.option_c, q.option_d]))


class BiologyData(TestCase):
    def test_biology_model_tests_import_held_back_and_still_make_an_exam(self):
        from django.core.management import call_command
        data = Path(__file__).parent / "data" / "ssc_biology"
        out = __import__("io").StringIO()
        files = lambda pat: [str(p) for p in sorted(data.glob(pat))]
        for _ in range(2):                                                     # re-run: no duplicates
            call_command("import_bank", *files("*_mcq*.txt"), stdout=out, stderr=out)
            call_command("import_sq", *files("*_sq*.txt"), stdout=out)
            call_command("import_cq", *files("*_cq.txt"), stdout=out)
        bio = Question.objects.filter(subject__name="জীববিজ্ঞান", subject__track__slug="ssc")
        self.assertEqual(bio.filter(qtype="mcq").count(), 125 + 50)           # 5 chapter tests of 25 + the mixed test
        self.assertEqual(bio.filter(qtype="sq").count(), 35 + 8)
        self.assertEqual(bio.filter(qtype="cq").count(), 34 + 3)              # ch4 CQ 4 is incomplete in the source
        self.assertFalse(bio.filter(reserved=False).exists())                 # model tests: never in the bank or practice
        self.assertEqual(bio.filter(qtype="mcq").values("chapter").distinct().count(), 5)
        for q in bio.filter(qtype="cq"):
            self.assertEqual([p["marks"] for p in q.parts], [1, 2, 3, 4])
        for q in bio.filter(qtype="mcq"):
            self.assertIn(q.correct, "abcd")
            self.assertTrue(all([q.option_a, q.option_b, q.option_c, q.option_d]))
        subj = bio.first().subject
        self.client.force_login(User.objects.create_user("b", "b@x.com", "pw12345!"))
        page = self.client.get(reverse("exam_practice") + f"?subject={subj.id}")
        self.assertEqual(page.context["page"].paginator.count, 0)
        r = self.client.post(reverse("exam_build"), {"subjects": [subj.id], "count": 25})
        self.assertEqual(Exam.objects.get().items.count(), 25)                # held-back questions fill the test
        self.assertRedirects(r, reverse("exam_take", args=[Exam.objects.get().pk]), fetch_redirect_response=False)


class BankTabs(TestCase):
    def test_boards_are_not_a_bank_tab_and_institutions_exclude_them(self):
        track = Track.objects.create(name="SSC", slug="ssc", kind="academic")
        subj = Subject.objects.create(track=track, name="Physics")
        src = Source.objects.create(name="ঢাকা বোর্ড ২০২৪", kind="board", year=2024)
        mcq(subj, 1, source=src)
        Source.objects.create(name="ঢাকা বিশ্ববিদ্যালয়", kind="university")
        inst = self.client.get(reverse("exam_bank") + "?tab=institution")
        self.assertContains(inst, "ঢাকা বিশ্ববিদ্যালয়")
        self.assertNotContains(inst, "ঢাকা বোর্ড ২০২৪")
        self.assertEqual(self.client.get(reverse("exam_bank") + "?tab=board").context["tab"], "subject")
        self.assertEqual(self.client.get(reverse("exam_bank")).status_code, 200)


class StudentProfile(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("stu", "s@x.com", "pw12345!")
        self.client.force_login(self.user)

    def save(self, **extra):
        data = {"username": "stu", "first_name": "Rakib", "last_name": "N", "phone": "", "birth_date": "2010-05-01", "gender": "m",
                "address": "Dhaka", "institution": "Govt School", "level": "ssc", "division": "science",
                "batch_year": "2027", **extra}
        return self.client.post(reverse("exam_profile"), data)

    def test_personal_and_academic_details_are_saved(self):
        self.assertEqual(self.client.get(reverse("exam_profile")).status_code, 200)
        self.assertRedirects(self.save(), reverse("exam_profile"))
        p = Profile.objects.get(user=self.user)
        self.assertEqual((p.level, p.division, p.batch_year, p.gender, p.address),
                         ("ssc", "science", 2027, "m", "Dhaka"))

    def test_school_levels_see_only_subject_and_board_tabs_and_have_no_division_for_junior_classes(self):
        self.save()
        r = self.client.get(reverse("exam_bank") + "?tab=institution")        # not allowed for SSC
        self.assertEqual(r.context["tabs"], ("subject",))
        self.assertEqual(r.context["tab"], "subject")
        self.save(level="c7", division="science")
        self.assertEqual(Profile.objects.get(user=self.user).division, "")                      # classes 6-8 have no division
        self.save(level="hsc")
        r = self.client.get(reverse("exam_bank") + "?tab=institution")
        self.assertEqual(r.context["tabs"], ("subject", "institution"))
        self.assertEqual(r.context["tab"], "institution")

    def test_visitors_without_a_level_see_every_tab(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("exam_bank")).context["tabs"], ("subject", "institution"))


class BackButtons(TestCase):
    def test_inner_pages_have_a_back_arrow(self):
        track = Track.objects.create(name="SSC", slug="ssc", kind="academic")
        subj = Subject.objects.create(track=track, name="Physics")
        mcq(subj, 1)
        user = User.objects.create_user("b", "b@x.com", "pw12345!")
        self.client.force_login(user)
        for url in (reverse("exam_subject", args=[subj.id]), reverse("exam_track", args=[track.slug]),
                    reverse("exam_practice") + f"?subject={subj.id}", reverse("exam_bank"),
                    reverse("exam_dashboard"), reverse("exam_profile"), reverse("exam_leaderboard")):
            self.assertContains(self.client.get(url), 'class="back"', msg_prefix=url)


class UsernameEdit(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("stu", "s@x.com", "pw12345!")
        User.objects.create_user("Taken", "t@x.com", "pw12345!")
        self.client.force_login(self.user)

    def test_username_can_be_changed_but_not_to_a_taken_one(self):
        base = {"first_name": "", "last_name": "", "phone": "", "birth_date": "", "gender": "", "address": "",
                "institution": "", "level": "", "division": "", "batch_year": ""}
        r = self.client.post(reverse("exam_profile"), {**base, "username": "taken"})   # case-insensitive clash
        self.assertContains(r, "আগেই নেওয়া হয়েছে")
        self.assertRedirects(self.client.post(reverse("exam_profile"), {**base, "username": "new_name"}),
                             reverse("exam_profile"))
        self.user.refresh_from_db()
        self.assertEqual(self.user.username, "new_name")

    def test_live_check(self):
        url = reverse("exam_username_check")
        self.assertTrue(self.client.get(url, {"u": "free_name"}).json()["ok"])
        self.assertFalse(self.client.get(url, {"u": "TAKEN"}).json()["ok"])
        self.assertFalse(self.client.get(url, {"u": "bad name!"}).json()["ok"])
        self.assertTrue(self.client.get(url, {"u": "stu"}).json()["ok"])             # your own name is fine


class AccountCard(TestCase):
    def test_password_and_logout_sit_together_and_google_only_users_set_a_password(self):
        u = User.objects.create_user("p", "p@x.com", "pw12345!")
        self.client.force_login(u)
        page = self.client.get(reverse("exam_profile"))
        self.assertContains(page, reverse("account_change_password"))
        self.assertContains(page, reverse("account_logout"))
        u.set_unusable_password(); u.save(); self.client.force_login(u)
        self.assertContains(self.client.get(reverse("exam_profile")), reverse("account_set_password"))


class LeaderboardRanges(TestCase):
    def test_weekly_and_monthly_boards_use_different_windows(self):
        from django.utils import timezone
        track = Track.objects.create(name="T", slug="t", kind="academic")
        subj = Subject.objects.create(track=track, name="S")
        a = User.objects.create_user("recent", "a@x.com", "pw12345!")
        b = User.objects.create_user("older", "b@x.com", "pw12345!")
        now = timezone.now()
        for u, days in ((a, 1), (b, 15)):
            Exam.objects.create(user=u, title="t", duration_minutes=5, score=5,
                                submitted_at=now - timezone.timedelta(days=days))
        page = self.client.get(reverse("exam_leaderboard"))      # both boards on one page, no tabs
        self.assertEqual([r["user__username"] for r in page.context["week"]], ["recent"])
        self.assertEqual({r["user__username"] for r in page.context["month"]}, {"recent", "older"})


def png(name="slip.png", body=b"\x89PNG\r\n\x1a\n" + b"0" * 50):
    from django.core.files.uploadedfile import SimpleUploadedFile
    return SimpleUploadedFile(name, body, content_type="image/png")


class ModelTestMix(TestCase):
    """Every model test is 60% unseen model-test questions and 40% open-bank questions."""
    def setUp(self):
        track = Track.objects.create(name="SSC", slug="ssc3", kind="academic")
        self.subj = Subject.objects.create(track=track, name="Physics")
        self.bank = [mcq(self.subj, i) for i in range(30)]
        self.held = [mcq(self.subj, 100 + i) for i in range(30)]
        Question.objects.filter(pk__in=[q.pk for q in self.held]).update(reserved=True)
        self.stu = User.objects.create_user("stu3", "s3@x.com", "pw12345!", is_staff=True)   # unlimited exams
        self.client.force_login(self.stu)

    def start(self, count=10):
        self.client.post(reverse("exam_build"), {"subjects": [self.subj.id], "count": count})
        return Exam.objects.latest("id")

    def test_sixty_percent_model_questions_forty_percent_bank(self):
        flags = list(self.start(10).items.values_list("question__reserved", flat=True))
        self.assertEqual((flags.count(True), flags.count(False)), (6, 4))

    def test_model_questions_never_repeat_for_the_same_student(self):
        a = set(self.start(20).items.filter(question__reserved=True).values_list("question_id", flat=True))
        b = set(self.start(20).items.filter(question__reserved=True).values_list("question_id", flat=True))
        self.assertEqual((len(a), len(b)), (12, 12))
        self.assertFalse(a & b)

    def test_when_unseen_model_questions_run_out_the_bank_fills_the_test(self):
        self.start(25); self.start(25)                            # 15 + 15 = all 30 model questions seen
        exam = self.start(10)
        self.assertEqual(exam.items.count(), 10)
        self.assertFalse(exam.items.filter(question__reserved=True).exists())

    def test_a_subject_with_no_model_questions_is_all_bank(self):
        Question.objects.filter(reserved=True).delete()
        self.assertEqual(self.start(10).items.filter(question__reserved=False).count(), 10)


class PremiumPlan(TestCase):
    def setUp(self):
        from . import plans
        self.plans = plans
        track = Track.objects.create(name="SSC", slug="ssc2", kind="academic")
        self.subj = Subject.objects.create(track=track, name="Physics")
        for i in range(4):
            mcq(self.subj, i)
        held = mcq(self.subj, 90); held.reserved = True; held.save()
        self.stu = User.objects.create_user("stu", "s@x.com", "pw12345!")
        self.client.force_login(self.stu)

    def start(self, count=50):
        return self.client.post(reverse("exam_build"), {"subjects": [self.subj.id], "count": count})

    def test_free_students_get_one_exam_a_week(self):
        self.start()
        self.assertEqual(Exam.objects.get().items.count(), 5)     # 4 bank questions + the unseen model-test one
        r = self.start()                                          # second in the same week is refused
        self.assertRedirects(r, reverse("exam_premium"), fetch_redirect_response=False)
        self.assertEqual(Exam.objects.count(), 1)
        Exam.objects.update(created=timezone.now() - timezone.timedelta(days=8))
        self.start()                                              # a week later it is open again
        self.assertEqual(Exam.objects.count(), 2)

    def test_free_students_are_also_capped_at_three_a_month(self):
        now = timezone.now()
        first = now.replace(day=1, hour=1, minute=0)
        for d in (1, 2, 3):                                       # three exams this month, all over a week ago
            e = Exam.objects.create(user=self.stu, title="t", duration_minutes=5)
            Exam.objects.filter(pk=e.pk).update(created=first)
        if (now - first).days < 8:
            self.skipTest("month too young to have a week-old exam")
        self.assertEqual((self.plans.week_left(self.stu), self.plans.month_left(self.stu)), (1, 0))
        self.assertEqual(self.plans.exams_left(self.stu), 0)
        self.assertRedirects(self.start(), reverse("exam_premium"), fetch_redirect_response=False)

    def test_payment_then_approval_makes_a_student_premium_for_a_year(self):
        from .models import Subscription
        r = self.client.post(reverse("exam_premium"), {"method": "bkash", "sender_number": "017", "txn_id": "tx1",
                                                       "proof": png()})
        sub = Subscription.objects.get()
        self.assertEqual((sub.status, sub.amount), ("pending", 199))
        self.assertFalse(self.plans.is_premium(self.stu))         # waiting is not premium
        dup = self.client.post(reverse("exam_premium"), {"method": "nagad", "sender_number": "018", "txn_id": "TX1",
                                                         "proof": png()})
        self.assertContains(dup, "আগেই জমা")                      # same transaction id cannot be reused
        self.plans.approve(sub)
        self.assertTrue(self.plans.is_premium(self.stu))
        self.assertEqual((sub.ends_at - sub.starts_at).days, 365)
        for _ in range(4):
            self.start()
        self.assertEqual(Exam.objects.count(), 4)                 # no monthly limit

    def test_only_admins_approve_payments_in_the_panel(self):
        from .models import Subscription
        sub = Subscription.objects.create(user=self.stu, method="bkash", sender_number="1", txn_id="T9")
        self.assertEqual(self.client.get(reverse("panel_payments")).status_code, 403)
        admin = User.objects.create_user("boss", "b@x.com", "pw12345!", is_staff=True, is_superuser=True)
        self.client.force_login(admin)
        self.client.post(reverse("panel_payments"), {"id": sub.pk, "do": "approve"})
        sub.refresh_from_db()
        self.assertEqual(sub.status, "active")


class StreakAndFriends(TestCase):
    def setUp(self):
        self.a = User.objects.create_user("alice", "a@x.com", "pw12345!")
        self.b = User.objects.create_user("bobby", "b@x.com", "pw12345!")

    def exam(self, user, days_ago, correct):
        from django.utils import timezone
        return Exam.objects.create(user=user, title="t", duration_minutes=5, correct=correct,
                                   submitted_at=timezone.now() - timezone.timedelta(days=days_ago))

    def test_streak_counts_consecutive_days_and_points_come_from_correct_answers(self):
        from . import activity
        self.exam(self.a, 0, 3); self.exam(self.a, 1, 2); self.exam(self.a, 3, 5)   # gap on day 2
        s = activity.summary(self.a)
        self.assertEqual(s["streak"], 2)
        self.assertEqual(sum(d["points"] for d in activity.week(activity.daily_points(self.a))) % 10, 0)
        self.assertEqual(activity.daily_points(self.a)[__import__("django.utils.timezone", fromlist=["x"]).localdate()], 30)
        self.assertEqual(len(s["week"]), 7)
        self.assertEqual(s["week"][0]["date"].weekday(), 5)                        # weeks start on Saturday

    def test_friend_request_accept_and_remove(self):
        from . import friends
        self.client.force_login(self.a)
        self.client.post(reverse("exam_friends"), {"do": "send", "user": self.b.pk})
        self.assertEqual(friends.outgoing(self.a).count(), 1)
        self.assertEqual(list(friends.friends_of(self.a)), [])                    # pending is not a friend yet
        self.client.post(reverse("exam_friends"), {"do": "accept", "user": self.a.pk})   # alice cannot accept her own request
        self.assertEqual(list(friends.friends_of(self.a)), [])
        self.client.force_login(self.b)
        self.assertEqual(self.client.get(reverse("exam_friends")).context["incoming"].count(), 1)
        self.client.post(reverse("exam_friends"), {"do": "accept", "user": self.a.pk})
        self.assertEqual([u.username for u in friends.friends_of(self.b)], ["alice"])
        self.assertEqual([u.username for u in friends.friends_of(self.a)], ["bobby"])
        self.exam(self.a, 0, 4)
        row = self.client.get(reverse("exam_friends")).context["rows"][0]
        self.assertEqual((row["u"].username, row["streak"], row["week_points"]), ("alice", 1, 40))
        self.client.post(reverse("exam_friends"), {"do": "remove", "user": self.a.pk})
        self.assertEqual(list(friends.friends_of(self.b)), [])

    def test_a_crossed_request_becomes_a_friendship_and_self_request_is_refused(self):
        from . import friends
        self.assertEqual(friends.send(self.a, self.a), "self")
        friends.send(self.a, self.b)
        self.assertEqual(friends.send(self.b, self.a), "accepted")
        self.assertEqual(friends.send(self.a, self.b), "already")

    def test_search_needs_three_letters_and_dashboard_shows_the_week(self):
        self.client.force_login(self.a)
        self.assertEqual(self.client.get(reverse("exam_friends") + "?q=bo").context["found"], [])
        self.assertEqual([x["u"].username for x in self.client.get(reverse("exam_friends") + "?q=bob").context["found"]], ["bobby"])
        self.assertContains(self.client.get(reverse("exam_dashboard")), "aw-days")


class ProgressPage(TestCase):
    def test_progress_page_shows_stats_calendar_and_badges(self):
        from django.utils import timezone
        u = User.objects.create_user("prog", "p@x.com", "pw12345!")
        self.client.force_login(u)
        page = self.client.get(reverse("exam_dashboard"))
        self.assertEqual(page.status_code, 200)
        self.assertIsNone(page.context["rank"])                       # no exam yet, no rank
        Exam.objects.create(user=u, title="t", duration_minutes=5, correct=6, submitted_at=timezone.now())
        Exam.objects.create(user=User.objects.create_user("o", "o@x.com", "pw12345!"), title="t", duration_minutes=5,
                            correct=9, submitted_at=timezone.now())
        page = self.client.get(reverse("exam_dashboard"))
        self.assertEqual((page.context["points"], page.context["rank"]), (60, 2))   # one student is ahead
        self.assertTrue(any(b["earned"] and b["key"] == "first" for b in page.context["badges"]))
        self.assertTrue(any(d["active"] and d["today"] for w in page.context["month"] for d in w))


class PaymentReceipt(TestCase):
    def setUp(self):
        self.stu = User.objects.create_user("stu", "s@x.com", "pw12345!")
        self.client.force_login(self.stu)
        self.url = reverse("exam_premium")

    def pay(self, **kw):
        data = {"method": "rocket", "sender_number": "017", "proof": png(), **kw}
        return self.client.post(self.url, {k: v for k, v in data.items() if v is not None})

    def test_transaction_id_is_optional_but_receipt_and_the_rest_are_required(self):
        from .models import Subscription
        self.pay(txn_id="")
        self.pay(txn_id="")                                              # two payments without an id are fine
        self.assertEqual(Subscription.objects.count(), 2)
        for missing in ("method", "sender_number", "proof"):
            r = self.pay(**{missing: None})
            self.assertEqual(r.status_code, 200, missing)                # form redisplayed, nothing saved
        self.assertEqual(Subscription.objects.count(), 2)

    def test_only_png_jpg_and_pdf_are_accepted_judged_by_content_not_name(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .models import PaymentProof, Subscription
        fake = SimpleUploadedFile("evil.png", b"<script>alert(1)</script>", content_type="image/png")
        self.assertContains(self.pay(proof=fake), "শুধু PNG")
        big = png(body=b"\x89PNG\r\n\x1a\n" + b"0" * (3 * 1024 * 1024))
        self.assertContains(self.pay(proof=big), "৩ MB")
        pdf = SimpleUploadedFile("slip.pdf", b"%PDF-1.4 test", content_type="application/pdf")
        jpg = SimpleUploadedFile("slip.jpg", b"\xff\xd8\xff\xe0" + b"0" * 20, content_type="image/jpeg")
        self.pay(proof=pdf); self.pay(proof=jpg)
        self.assertEqual(Subscription.objects.count(), 2)
        self.assertEqual(sorted(PaymentProof.objects.values_list("content_type", flat=True)),
                         ["application/pdf", "image/jpeg"])

    def test_only_payment_admins_can_open_a_receipt(self):
        from .models import Subscription
        self.pay()
        sub = Subscription.objects.get()
        link = reverse("panel_payment_proof", args=[sub.pk])
        self.assertEqual(self.client.get(link).status_code, 403)         # the student themself cannot
        boss = User.objects.create_user("boss", "b@x.com", "pw12345!", is_staff=True, is_superuser=True)
        self.client.force_login(boss)
        r = self.client.get(link)
        self.assertEqual((r.status_code, r["Content-Type"], r["X-Content-Type-Options"]), (200, "image/png", "nosniff"))
        self.assertContains(self.client.get(reverse("panel_payments")), link)
        self.assertEqual(self.client.get(reverse("exam_home")).context["hud"]["notes"][0]["url"], reverse("panel_payments"))
        self.assertContains(self.client.get(reverse("panel_home")), 'class="pcount"')   # badge shows the waiting payment
        mod = User.objects.create_user("mod", "m@x.com", "pw12345!", is_staff=True)
        mod.groups.add(__import__("django.contrib.auth.models", fromlist=["Group"]).Group.objects.get_or_create(name="Moderator")[0])
        self.client.force_login(mod)
        self.assertEqual(self.client.get(reverse("panel_payments")).status_code, 403)   # moderators cannot

    def test_page_shows_the_payment_number(self):
        self.assertContains(self.client.get(self.url), "01774517825")


class PublicProfile(TestCase):
    def setUp(self):
        from django.utils import timezone
        self.me = User.objects.create_user("meena", "meena@x.com", "pw12345!")
        self.pal = User.objects.create_user("palash", "secret-mail@x.com", "pw12345!", first_name="Pal")
        p = Profile.objects.get(user=self.pal)
        p.phone, p.address, p.institution, p.level, p.batch_year = "01711111111", "12 Hidden Road", "Secret School", "ssc", 2027
        p.save()
        Exam.objects.create(user=self.pal, title="t", duration_minutes=5, correct=7, submitted_at=timezone.now())
        self.client.force_login(self.me)
        self.url = reverse("exam_public_profile", args=["palash"])

    def befriend(self):
        from .models import Friendship
        Friendship.objects.create(from_user=self.me, to_user=self.pal, status="accepted")

    def test_a_stranger_sees_no_stats_and_no_private_details(self):
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        self.assertFalse(page.context["is_friend"])
        self.assertNotIn("p", page.context)                           # the stats are not even handed to the template
        for secret in ("secret-mail", "01711111111", "Hidden Road", "Secret School"):
            self.assertNotContains(page, secret)

    def test_a_friend_sees_progress_but_never_contact_details_or_school(self):
        self.befriend()
        page = self.client.get(self.url)
        self.assertEqual((page.context["p"]["points"], page.context["p"]["streak"], page.context["p"]["rank"]), (70, 1, 1))
        self.assertContains(page, "এসএসসি")                                   # batch is fine to show
        for secret in ("secret-mail", "01711111111", "Hidden Road", "Secret School"):
            self.assertNotContains(page, secret)

    def test_removing_a_friend_is_confirmed_in_the_page_and_still_works(self):
        from . import friends
        self.befriend()
        self.assertContains(self.client.get(reverse("exam_friends")), 'id="rmdlg"')     # confirm dialog is on the list
        self.assertContains(self.client.get(self.url), 'data-confirm-remove')
        self.client.post(reverse("exam_friends"), {"do": "remove", "user": self.pal.pk})
        self.assertEqual(list(friends.friends_of(self.me)), [])
        self.assertFalse(self.client.get(self.url).context["is_friend"])

    def test_profiles_need_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)


class ClassFilter(TestCase):
    """A student's class on their profile hides the other level's subjects on the home page, the exam
    builder and the quick-question card; visitors and students without a class see everything."""
    def setUp(self):
        self.ssc = Subject.objects.create(track=Track.objects.create(name="SSC", slug="ssc"), name="SSC Math")
        self.hsc = Subject.objects.create(track=Track.objects.create(name="HSC", slug="hsc"), name="HSC Math")
        mcq(self.ssc, 1)
        mcq(self.hsc, 2)
        self.user = User.objects.create_user("stu", "s@example.com", "pw12345678")
        self.client.force_login(self.user)

    def names(self, response):
        return {s["name"] if isinstance(s, dict) else s.name
                for s in (response.context["subjects"] if "subjects" in response.context else
                          [x for _, subs in response.context["tracks"] for x in subs])}

    def test_hsc_student_sees_only_hsc(self):
        Profile.objects.filter(user=self.user).update(level="hsc")
        self.assertEqual(self.names(self.client.get(reverse("exam_home"))), {"HSC Math"})
        self.assertEqual(self.names(self.client.get(reverse("exam_build"))), {"HSC Math"})
        for _ in range(5):
            self.assertEqual(self.client.get(reverse("exam_quick")).json()["subject"], "HSC Math")

    def test_ssc_student_sees_only_ssc(self):
        Profile.objects.filter(user=self.user).update(level="ssc")
        self.assertEqual(self.names(self.client.get(reverse("exam_home"))), {"SSC Math"})

    def test_no_class_shows_everything(self):
        self.assertEqual(self.names(self.client.get(reverse("exam_home"))), {"SSC Math", "HSC Math"})
        self.client.logout()
        self.assertEqual(self.names(self.client.get(reverse("exam_build"))), {"SSC Math", "HSC Math"})
