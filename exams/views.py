import random
import re

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.core.paginator import Paginator
from django.http import Http404, JsonResponse
from django.db.models import Count, F, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from django.utils import timezone

from . import roles
from .i18n import tr
from . import activity, friends as fr, plans
from .forms import ExamForm, PaymentForm, ProfileForm
User = get_user_model()
from .models import Chapter, Exam, ExamQuestion, Friendship, PaymentProof, Profile, Question, Source, Subject, Subscription, Track

MCQ_OK = Q(questions__status=Question.APPROVED, questions__qtype=Question.MCQ, questions__reserved=False)


def _hidden_tracks(request):
    """Track slugs this student does not need, from the class on their profile (an HSC student is not
    shown SSC content and the other way round). Nothing is hidden for visitors or an unset class."""
    prof = getattr(request.user, "profile", None) if request.user.is_authenticated else None
    return prof.bank_tracks_excluded if prof else []


def _scope(subject_ids, chapter_ids):
    """Question filter for a mixed selection: a subject with ticked chapters is limited to
    those chapters; a subject with none ticked means the whole subject."""
    by = {}
    for c in Chapter.objects.filter(pk__in=chapter_ids):
        by.setdefault(c.subject_id, []).append(c.pk)
    cond = Q()
    for sid in subject_ids:
        cond |= Q(subject_id=sid, chapter_id__in=by[sid]) if sid in by else Q(subject_id=sid)
    return cond


MODEL_SHARE = 0.6   # of every model test: questions this student has not met in an earlier exam


def draw_model_test(pool, user, count):
    """Pick `count` questions from `pool` for a model test: 60% unseen model-test questions
    (the held-back `reserved` ones this student has never had in an exam), the rest from the
    open bank. Whichever side runs short is topped up from the other, so a test is full whenever
    the pool is big enough."""
    seen = ExamQuestion.objects.filter(exam__user=user).values("question_id")
    held = list(pool.filter(reserved=True).exclude(pk__in=seen).order_by("?")[:count])
    open_ = list(pool.filter(reserved=False).order_by("?")[:count])
    n_held = min(len(held), round(count * MODEL_SHARE))
    n_open = min(len(open_), count - n_held)
    n_held = min(len(held), count - n_open)          # the bank was short: take more model questions
    chosen = held[:n_held] + open_[:n_open]
    random.shuffle(chosen)
    return chosen


def _top_students(limit, days=30):
    since = timezone.now() - timezone.timedelta(days=days)
    return (Exam.objects.filter(submitted_at__gte=since)
            .values("user__username").annotate(points=Sum("score"), exams=Count("id"))
            .order_by("-points")[:limit])


def home(request):
    hidden = _hidden_tracks(request)
    mcq = Count("questions", filter=MCQ_OK)
    by_track = {}
    for subj in Subject.objects.exclude(track__slug__in=hidden).annotate(mcq=mcq):
        by_track.setdefault(subj.track_id, []).append(subj)
    tracks = [(t, by_track.get(t.id, [])) for t in Track.objects.exclude(slug__in=hidden)]
    shown = Question.objects.filter(status=Question.APPROVED, reserved=False).exclude(subject__track__slug__in=hidden)
    sources = Source.objects.annotate(n=Count("questions", filter=Q(
        questions__status=Question.APPROVED))).filter(n__gt=0)
    return render(request, "exams/home.html", {
        "tracks": tracks, "sources": sources,
        "hero_q": shown.filter(qtype=Question.MCQ).select_related("subject").order_by("?").first(),
        "n_questions": shown.count(),
        "n_subjects": Subject.objects.exclude(track__slug__in=hidden).filter(MCQ_OK).distinct().count(),
        "n_banks": sources.count(),
        "n_tests": Exam.objects.filter(submitted_at__isnull=False).count(),
        "top": _top_students(5),
        # illustrative content for the "how it works" preview tabs
        "omr": [(i, i % 3 != 0) for i in range(1, 11)],
        "demo_lb": [(tr("তানভীর"), 128), (tr("নুসরাত"), 121), (tr("রাফি"), 117), (tr("মেহেরুন"), 109)]})


def quick_question(request):
    """One random approved MCQ as JSON, for the 'next question' button on the home card."""
    qs = Question.objects.filter(status=Question.APPROVED, qtype=Question.MCQ, reserved=False).exclude(
        subject__track__slug__in=_hidden_tracks(request))
    if not plans.is_premium(request.user):     # the home card only draws from the free questions
        qs = qs.filter(pk__in=plans.free_question_ids(Subject.objects.values("pk")))
    if request.GET.get("exclude", "").isdigit():
        qs = qs.exclude(pk=request.GET["exclude"])
    q = qs.select_related("subject").order_by("?").first()
    if not q:
        return JsonResponse({"empty": True})
    return JsonResponse({
        "id": q.pk, "subject": q.subject.name, "text": q.text, "correct": q.correct,
        "explanation": q.explanation, "options": [{"k": k, "v": v} for k, v in q.options]})


def track_detail(request, slug):
    track = get_object_or_404(Track, slug=slug)
    subjects = track.subjects.annotate(mcq=Count("questions", filter=MCQ_OK))
    sources = Source.objects.filter(questions__subject__track=track,
                                    questions__status=Question.APPROVED, questions__reserved=False)\
        .annotate(n=Count("questions")).distinct()
    return render(request, "exams/track.html", {
        "track": track, "subjects": subjects, "sources": sources})


def bank(request):
    """Question bank: subject cards, or institutions (universities A-Z, then boards / jobs), with search."""
    approved = Q(questions__status=Question.APPROVED, questions__reserved=False)
    sources = list(Source.objects.annotate(n=Count("questions", filter=approved),
                                           held=Count("questions", filter=Q(questions__reserved=True)))
                   )
    sources = [x for x in sources if not (x.n == 0 and x.held)]   # model tests live only in exams

    def by_kind(kind):
        items = (x for x in sources if x.kind == kind)
        if kind == "board":                       # newest exam year first, then board name
            return sorted(items, key=lambda x: (-(x.year or 0), x.name))
        return sorted(items, key=lambda x: x.name)

    prof = getattr(request.user, "profile", None) if request.user.is_authenticated else None
    tabs = prof.bank_tabs if prof else ("subject", "institution")   # school levels have no institution tab; boards live under each subject
    tab = request.GET.get("tab") if request.GET.get("tab") in tabs else "subject"
    letters = {}
    for x in by_kind("university"):          # Bangla alphabetical order, grouped by first letter
        letters.setdefault(x.name[:1], []).append(x)
    others = [(tr(label), by_kind(k)) for k, label in Source.KINDS[1:] if k != "board" and by_kind(k)]
    board_groups = {}                          # boards get their own tab, grouped by exam year (newest first)
    for x in by_kind("board"):
        board_groups.setdefault(x.year, []).append(x)
    return render(request, "exams/bank.html", {
        "tab": tab, "tabs": tabs,
        "board_groups": list(board_groups.items()),
        "tracks": Track.objects.all(),
        "subjects": Subject.objects.select_related("track").exclude(
            track__slug__in=_hidden_tracks(request)).annotate(
            n=Count("questions", filter=approved, distinct=True), chs=Count("chapters", distinct=True)),
        "uni_groups": list(letters.items()), "other_groups": others})


def subject_detail(request, pk):
    """Subject page: MCQ / CQ / SQ switch in place; each shows chapterwise, school, madrasa and board
    lists with practice and test buttons."""
    subject = get_object_or_404(Subject.objects.select_related("track"), pk=pk)
    labels = {"chapter": tr("অধ্যায় ভিত্তিক"), "school": tr("স্কুল"), "madrasa": tr("মাদ্রাসা"), "board": tr("বোর্ড")}
    types = []
    for t, label in ((Question.MCQ, "MCQ"), (Question.CQ, tr("সৃজনশীল")), (Question.SQ, tr("সংক্ষিপ্ত প্রশ্ন"))):
        rows = _paper_rows(subject, t)
        if rows.get("chapter") or any(rows.get(k) for k in SUBJECT_TABS):
            types.append({"type": t, "label": label, "n": sum(r["n"] for r in rows.get("chapter", [])),
                          "tabs": [(k, labels[k], rows[k]) for k in SUBJECT_TABS if rows.get(k)]})
            if t == Question.CQ:        # ক / খ: practise just that part of every creative question (no timed test)
                # Maths creative questions have three parts (ক, গ, ঘ), so only the other subjects get a খ pill.
                has_kha = any(len(parts) >= 4 for parts in subject.questions.filter(
                    qtype=Question.CQ, status=Question.APPROVED, reserved=False).values_list("parts", flat=True))
                for i, label in enumerate(("ক (জ্ঞানমূলক)", "খ (অনুধাবন)")[:2 if has_kha else 1]):
                    types.append({**types[-1 - i], "type": f"cq{i}", "qtype": "cq", "part": i, "label": tr(label)})
    want = request.GET.get("type")
    for t in types:
        t.setdefault("qtype", t["type"])
    return render(request, "exams/subject.html", {
        "subject": subject, "types": types,
        "active": want if any(t["type"] == want for t in types) else (types[0]["type"] if types else "")})


TYPES = (Question.MCQ, Question.CQ, Question.SQ)
# Default time per question when a test does not set its own: MCQ 1 min, CQ 25 min, SQ 3 min.
MINUTES_PER = {Question.MCQ: 1, Question.CQ: 25, Question.SQ: 3}


def _qtype(request):
    t = request.GET.get("type")
    return t if t in TYPES else Question.MCQ


def practice(request):
    """Questions with instant answers (MCQ) or model answers to reveal (CQ / SQ), switchable by
    `type`. Without a selection, start at the subject list."""
    subject_ids = [int(x) for x in request.GET.getlist("subject") if x.isdigit()]
    chapter_ids = [int(x) for x in request.GET.getlist("chapter") if x.isdigit()]
    source_id = request.GET.get("source", "")
    kind = _qtype(request)
    part = int(request.GET["part"]) if request.GET.get("part", "") in ("0", "1") and kind == Question.CQ else None
    if not (subject_ids or chapter_ids or source_id):
        return redirect(reverse("exam_build") + "?mode=quick" + (f"&type={kind}" if kind != Question.MCQ else ""))
    if not request.user.is_authenticated:      # the bank is open to browse; practising needs an account
        return redirect_to_login(request.get_full_path(), "account_login")
    scope =Question.objects.filter(status=Question.APPROVED, reserved=False)
    if subject_ids:
        scope = scope.filter(_scope(subject_ids, chapter_ids))
    elif chapter_ids:
        scope = scope.filter(chapter_id__in=chapter_ids)
    if source_id.isdigit():
        scope = scope.filter(source_id=source_id)
    locked = 0
    if not plans.is_premium(request.user):     # Free: a fixed 100 per subject and type; the rest need Premium
        full = scope.filter(qtype=kind).count()
        scope = scope.filter(pk__in=plans.free_question_ids(scope.values("subject_id").distinct()))
        locked = full - scope.filter(qtype=kind).count()
    qs = scope.filter(qtype=kind).select_related("subject", "chapter", "source")
    page = Paginator(qs.order_by("id"), 10).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    have = dict(scope.values_list("qtype").annotate(n=Count("id")))
    type_tabs = []
    for t, label in ((Question.MCQ, "MCQ"), (Question.CQ, "সৃজনশীল"), (Question.SQ, "সংক্ষিপ্ত প্রশ্ন")):
        p = params.copy()
        p.pop("part", None)
        p["type"] = t
        type_tabs.append({"type": t, "label": label, "n": have.get(t, 0), "qs": p.urlencode()})
    chapter_tabs = []
    if len(subject_ids) == 1:           # chapter pills (with counts for this type) for the one subject
        base = request.GET.copy()
        for k in ("page", "chapter"):
            base.pop(k, None)
        subj_scope = scope.filter(subject_id=subject_ids[0], qtype=kind) if chapter_ids else qs
        per = dict(subj_scope.values_list("chapter_id").annotate(n=Count("id")))
        for c in Chapter.objects.filter(subject_id=subject_ids[0]):
            if per.get(c.pk):
                p = base.copy()
                p["chapter"] = c.pk
                chapter_tabs.append({"name": c.name, "n": per[c.pk], "qs": p.urlencode(), "on": c.pk in chapter_ids})
        chapter_tabs.insert(0, {"name": tr("সব অধ্যায়"), "n": sum(per.values()), "qs": base.urlencode(), "on": not chapter_ids})
    chips = [s.name for s in Subject.objects.filter(pk__in=subject_ids)]
    chips += [c.name for c in Chapter.objects.filter(pk__in=chapter_ids)]
    chips += dict.fromkeys(t.name for t in Track.objects.filter(subjects__pk__in=subject_ids))
    if source_id.isdigit():
        chips += [x.name for x in Source.objects.filter(pk=source_id)]
    return render(request, "exams/practice.html", {
        "page": page, "chips": chips, "qs": params.urlencode(), "kind": kind, "part": part, "type_tabs": type_tabs,
        "chapter_tabs": chapter_tabs, "locked": locked, "free_n": plans.FREE_QUESTIONS})


def _start_exam(request, title, items):
    """Make a timed exam of `items` (MCQ first, then CQ, then SQ) for the signed-in student."""
    order = {Question.MCQ: 0, Question.CQ: 1, Question.SQ: 2}
    items = sorted(items, key=lambda q: order[q.qtype])
    exam = Exam.objects.create(
        user=request.user, title=title[:200],
        duration_minutes=sum(MINUTES_PER[q.qtype] for q in items),
        negative=0.25 if items[0].subject.track.kind == "admission" else 0)
    ExamQuestion.objects.bulk_create(
        ExamQuestion(exam=exam, question=q, order=i) for i, q in enumerate(items, 1))
    return redirect("exam_take", pk=exam.pk)


def _can_start(request):
    """True when the student may start another exam; otherwise sets the message and returns False."""
    if plans.exams_left(request.user) != 0:
        return True
    messages.warning(request, tr("এই মাসের ফ্রি পরীক্ষা শেষ। আনলিমিটেড পরীক্ষার জন্য প্রিমিয়াম নাও।")
                     if plans.week_left(request.user) else
                     tr("এই সপ্তাহের ফ্রি পরীক্ষা শেষ। আনলিমিটেড পরীক্ষার জন্য প্রিমিয়াম নাও।"))
    return False


SUBJECT_TABS = ("chapter", "school", "madrasa", "board")


def _paper_rows(subject, qtype):
    """For one subject and question type: {tab: [rows]} for chapterwise / school / madrasa / board.
    A row is something the student can practise or take as a test."""
    open_ = Q(questions__status=Question.APPROVED, questions__qtype=qtype, questions__reserved=False)
    out = {"chapter": [{"name": c.name, "n": c.n, "key": "chapter", "id": c.pk}
                       for c in subject.chapters.annotate(n=Count("questions", filter=open_)) if c.n]}
    src = Q(questions__subject=subject, questions__status=Question.APPROVED, questions__qtype=qtype,
            questions__reserved=False)
    for x in Source.objects.filter(kind__in=SUBJECT_TABS).annotate(n=Count("questions", filter=src)
                                                                  ).order_by("-year", "name"):
        if x.n:
            short = re.sub(r"\s*[০-৯0-9]{4}\s*$", "", x.name) if x.year else x.name   # the year heads the group
            out.setdefault(x.kind, []).append({"name": short or x.name, "n": x.n, "key": "source", "id": x.pk,
                                               "year": x.year})
    return out


@require_POST
def subject_type(request, pk, qtype):
    """Starts a timed test from one chapter or paper of a subject; the lists live on the subject page."""
    if qtype not in TYPES:
        raise Http404
    subject = get_object_or_404(Subject.objects.select_related("track"), pk=pk)
    if not request.user.is_authenticated:
        return redirect_to_login(reverse("exam_subject", args=[pk]), "account_login")
    if not _can_start(request):
        return redirect("exam_premium")
    scope = Question.objects.filter(subject=subject, qtype=qtype, status=Question.APPROVED
                                    ).select_related("subject__track")
    if request.POST.get("chapter", "").isdigit():
        part = scope.filter(chapter_id=request.POST["chapter"])
    elif request.POST.get("source", "").isdigit():
        part = scope.filter(source_id=request.POST["source"])
    else:
        raise Http404
    items = list(part.order_by("?")[:100])
    if not items:
        raise Http404
    return _start_exam(request, f"{subject.name} — {dict(Question.TYPES)[qtype]}", items)


def source_detail(request, pk):
    """One past paper (a board year, a university, a job exam): its size, then "start exam" (the whole
    paper as a timed test) or "view questions" (practice)."""
    source = get_object_or_404(Source, pk=pk)
    qs = Question.objects.filter(status=Question.APPROVED, source=source).select_related("subject__track")
    items = list(qs.order_by("qtype", "id"))
    if not items:
        raise Http404
    minutes = sum(MINUTES_PER[q.qtype] for q in items)
    if request.method == "POST":
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), "account_login")
        if not _can_start(request):
            return redirect("exam_premium")
        return _start_exam(request, source.name, items)
    return render(request, "exams/source.html", {
        "source": source, "minutes": minutes, "n": len(items),
        "mcq": sum(q.qtype == Question.MCQ for q in items)})


def build(request):
    """Exam hub: pick topics, then start a timed model test or quick practice.
    Quick practice is open to everyone; creating a timed test needs an account."""
    if request.method == "POST" and not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path(), "account_login")
    picked = request.POST.getlist("subjects") or request.GET.getlist("subject")
    form = ExamForm(request.POST or None, initial={"source": request.GET.get("source") or None})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        left = plans.exams_left(request.user)
        if left == 0:                                    # Free allowance used up
            messages.warning(request, tr("এই মাসের ফ্রি পরীক্ষা শেষ। আনলিমিটেড পরীক্ষার জন্য প্রিমিয়াম নাও।")
                             if plans.week_left(request.user) else
                             tr("এই সপ্তাহের ফ্রি পরীক্ষা শেষ। আনলিমিটেড পরীক্ষার জন্য প্রিমিয়াম নাও।"))
            return redirect("exam_premium")
        pool = Question.objects.filter(status=Question.APPROVED).filter(
            _scope([x.pk for x in d["subjects"]], [c.pk for c in d["chapters"]]))
        if d["source"]:
            pool = pool.filter(source=d["source"])
        wanted = {Question.MCQ: d["count"], Question.CQ: d["cq"], Question.SQ: d["sq"]}
        chosen = []                                     # MCQ section first, then CQ, then SQ
        for t, n in wanted.items():
            if n:
                chosen += draw_model_test(pool.filter(qtype=t), request.user, n)
        if not chosen:
            form.add_error(None, tr("এই নির্বাচনে এখনো কোনো প্রকাশিত প্রশ্ন নেই।"))
        else:
            if len(chosen) < sum(wanted.values()):
                messages.info(request, f"Only {len(chosen)} questions match - test shortened.")
            first = d["subjects"][0]
            exam = Exam.objects.create(
                user=request.user,
                title=", ".join(s.name for s in d["subjects"])[:200],
                duration_minutes=d["minutes"] or sum(MINUTES_PER[q.qtype] for q in chosen),
                negative=0.25 if first.track.kind == "admission" else 0)
            ExamQuestion.objects.bulk_create(
                ExamQuestion(exam=exam, question=q, order=i) for i, q in enumerate(chosen, 1))
            return redirect("exam_take", pk=exam.pk)
    # Per type, how many questions practice can show ("p": open bank only) and a test can draw
    # from ("t": the bank plus held-back model-test questions). Ordered MCQ, CQ, SQ.
    def counts(rel):
        ok = {f"{rel}__status": Question.APPROVED}
        out = {}
        for t in TYPES:
            out[f"t_{t}"] = Count(rel, filter=Q(**ok, **{f"{rel}__qtype": t}), distinct=True)
            out[f"p_{t}"] = Count(rel, filter=Q(**ok, **{f"{rel}__qtype": t, f"{rel}__reserved": False}),
                                  distinct=True)
        return out

    def row(o):
        return {"p": ",".join(str(getattr(o, f"p_{t}")) for t in TYPES),
                "t": ",".join(str(getattr(o, f"t_{t}")) for t in TYPES),
                "n": sum(getattr(o, f"t_{t}") for t in TYPES)}

    subjects = [{"id": s.pk, "name": s.name, "track": s.track.name, "kind": s.track.kind, "chs": s.chs, **row(s)}
                for s in Subject.objects.exclude(
                    track__slug__in=_hidden_tracks(request)).select_related("track").annotate(
                    chs=Count("chapters", distinct=True), **counts("questions")).order_by("track__order", "track__name", "name")]
    chapters = [{"id": c.pk, "name": c.name, "subject": c.subject_id, **row(c)}
                for c in Chapter.objects.filter(subject__in=[s["id"] for s in subjects])
                .annotate(**counts("questions"))]
    return render(request, "exams/build.html", {
        "form": form, "subjects": subjects, "chapters": chapters,
        "picked_subjects": [int(x) for x in picked if str(x).isdigit()],
        "picked_chapters": [int(x) for x in request.POST.getlist("chapters") if x.isdigit()],
        "picked": {k: request.POST.get(k, "") for k in ("count", "cq", "sq")},
        "count_choices": (10, 20, 25, 30, 50, 100),
        "picked_count": int(request.POST["count"]) if request.POST.get("count", "").isdigit() else 25,
        "qtype": _qtype(request),
        "mode": "quick" if request.GET.get("mode") == "quick" else "mock",
        "exams_left": plans.exams_left(request.user) if request.user.is_authenticated else None})


@login_required(login_url="account_login")
def take(request, pk):
    exam = get_object_or_404(Exam, pk=pk, user=request.user)
    if exam.submitted_at:
        return redirect("exam_result", pk=pk)
    items = list(exam.items.select_related("question"))
    if request.method == "POST":
        answers = {i.question_id: request.POST.get(f"q{i.question_id}", "") for i in items}
        exam.submit({k: v for k, v in answers.items() if v in ("a", "b", "c", "d")})
        return redirect("exam_result", pk=pk)
    remaining = max(0, int((exam.deadline - timezone.now()).total_seconds()))
    return render(request, "exams/take.html", {
        "exam": exam, "items": items, "remaining": remaining})


@login_required(login_url="account_login")
def result(request, pk):
    exam = get_object_or_404(Exam, pk=pk, user=request.user)
    if not exam.submitted_at:
        return redirect("exam_take", pk=pk)
    items = list(exam.items.select_related("question", "question__chapter"))
    written = [i for i in items if i.question.qtype != Question.MCQ]
    items = [i for i in items if i.question.qtype == Question.MCQ]
    by_chapter = {}
    for i in items:
        name = i.question.chapter.name if i.question.chapter else "General"
        row = by_chapter.setdefault(name, [0, 0])
        row[1] += 1
        row[0] += i.is_correct is True
    return render(request, "exams/result.html", {
        "exam": exam, "items": items, "written": written,
        "by_chapter": [(n, r, t, round(100 * r / t)) for n, (r, t) in by_chapter.items()]})


def _pct(rows):
    return [{**r, "pct": round(100 * r["right"] / r["total"])} for r in rows if r["total"]]


@login_required(login_url="account_login")
def dashboard(request):
    """Progress page: banner and stats, this week, month calendar, subject report, badges, recent exams."""
    me = request.user
    graded = ExamQuestion.objects.filter(exam__user=me, exam__submitted_at__isnull=False,
                                         question__qtype=Question.MCQ)   # written items are not marked
    stats = dict(total=Count("id"), right=Count("id", filter=Q(is_correct=True)))
    subjects = _pct(graded.values(name=F("question__subject__name")).annotate(**stats).order_by("name"))
    chapters = _pct(graded.filter(question__chapter__isnull=False).values(
        name=F("question__chapter__name"), subject=F("question__subject__name")).annotate(**stats))
    for sj in subjects:
        sj["chapters"] = sorted((c for c in chapters if c["subject"] == sj["name"]), key=lambda c: c["pct"])
    weak = sorted((c for c in chapters if c["total"] >= 3), key=lambda c: c["pct"])[:5]
    total = sum(x["total"] for x in subjects)
    right = sum(x["right"] for x in subjects)
    done = me.exams.filter(submitted_at__isnull=False)
    days = activity.daily_points(me)
    mine = done.aggregate(c=Sum("correct"))["c"] or 0
    rank = (Exam.objects.filter(submitted_at__isnull=False).values("user").annotate(c=Sum("correct"))
            .filter(c__gt=mine).count() + 1) if mine else None
    prof, _ = Profile.objects.get_or_create(user=me)
    batch = " ".join(x for x in (prof.get_level_display() if prof.level else "", str(prof.batch_year or "")) if x)
    act = activity.summary(me, study=True)
    return render(request, "exams/dashboard.html", {
        "n_exams": done.count(), "overall": round(100 * right / total) if total else 0,
        "exams": done[:8], "open_exams": me.exams.filter(submitted_at__isnull=True)[:3],
        "subjects": subjects, "weak": weak, "act": act, "batch": batch,
        "points": mine * activity.POINTS_PER_CORRECT, "rank": rank,
        "month": activity.month_grid(days), "month_label": timezone.localdate(),
        "badges": activity.badges({"exams": done.count(), "best_streak": activity.best_streak(days),
                                   "correct": right, "answered": total})})


def leaderboard(request):
    mine = []
    if request.user.is_authenticated:                      # you and your friends, this week
        group = [request.user, *fr.friends_of(request.user)]
        mine = sorted(({"user": u.username, "points": activity.summary(u)["week_points"], "me": u.pk == request.user.pk}
                       for u in group), key=lambda r: -r["points"])
    return render(request, "exams/leaderboard.html", {
        "week": _top_students(20, 7), "month": _top_students(20, 30), "friends_board": mine if len(mine) > 1 else []})


@login_required(login_url="account_login")
def public_profile(request, username):
    """A student's profile as friends see it: progress only. Contact details, birth date, address and school never appear."""
    who = get_object_or_404(User, username=username, is_active=True)
    link = fr.between(request.user, who) if who.pk != request.user.pk else None
    is_friend = who.pk == request.user.pk or bool(link and link.status == "accepted")
    prof = Profile.objects.filter(user=who).first()
    ctx = {"who": who, "is_friend": is_friend, "link": link, "is_me": who.pk == request.user.pk}
    if is_friend:
        ctx.update(p=activity.progress(who), month=activity.month_grid(activity.daily_points(who)),
                   month_label=timezone.localdate(),
                   batch=" ".join(x for x in (prof.get_level_display() if prof and prof.level else "",
                                              str(prof.batch_year) if prof and prof.batch_year else "") if x))
    return render(request, "exams/public_profile.html", ctx)


@login_required(login_url="account_login")
def friends(request):
    """Friends: search students, send/accept/decline requests, see each friend's streak and week."""
    me = request.user
    if request.method == "POST":
        do, other = request.POST.get("do"), User.objects.filter(pk=request.POST.get("user") or 0).first()
        if other and do == "send":
            msg = {"sent": "অনুরোধ পাঠানো হয়েছে।", "accepted": "তোমরা এখন বন্ধু!", "waiting": "অনুরোধ আগেই পাঠানো হয়েছে।",
                   "already": "তোমরা আগেই বন্ধু।", "self": "নিজেকে বন্ধু বানানো যায় না।"}[fr.send(me, other)]
            messages.info(request, tr(msg))
        elif other and do in ("accept", "decline"):
            link = Friendship.objects.filter(from_user=other, to_user=me, status="pending").first()
            if link and do == "accept":
                link.status = "accepted"
                link.save(update_fields=["status"])
            elif link:
                link.delete()
        elif other and do == "remove":
            link = fr.between(me, other)
            if link:
                link.delete()
        return redirect("exam_friends")
    q = request.GET.get("q", "").strip()
    found = []
    if len(q) >= 3:
        taken = {f.pk for f in fr.friends_of(me)}
        found = [{"u": u, "friend": u.pk in taken} for u in
                 User.objects.filter(username__icontains=q, is_active=True).exclude(pk=me.pk)[:8]]
    rows = []
    for f in fr.friends_of(me)[:50]:
        s = activity.summary(f)
        rows.append({"u": f, "streak": s["streak"], "week_points": s["week_points"], "today": any(d["active"] and d["today"] for d in s["week"])})
    return render(request, "exams/friends.html", {
        "q": q, "found": found, "rows": sorted(rows, key=lambda r: -r["week_points"]),
        "incoming": fr.incoming(me), "outgoing": fr.outgoing(me)})


def cq_practice(request):
    """Old address of the separate CQ page: CQ and SQ now live in practice, under the type switch."""
    params = request.GET.copy()
    if params.get("type") not in (Question.CQ, Question.SQ):
        params["type"] = Question.CQ
    for k in ("page", "shuffle"):
        params.pop(k, None)
    return redirect(reverse("exam_practice") + "?" + params.urlencode())


@login_required(login_url="account_login")
def profile(request):
    prof, _ = Profile.objects.get_or_create(user=request.user)
    form = ProfileForm(request.POST or None, instance=prof, user=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, tr("প্রোফাইল সংরক্ষণ করা হয়েছে।"))
        return redirect("exam_profile")
    done = request.user.exams.filter(submitted_at__isnull=False)
    totals = ExamQuestion.objects.filter(exam__in=done, question__qtype=Question.MCQ).aggregate(
        n=Count("id"), right=Count("id", filter=Q(is_correct=True)))
    return render(request, "exams/profile.html", {
        "form": form, "role": roles.label(request.user), "role_key": roles.role(request.user),
        "n_exams": done.count(), "accuracy": round(100 * totals["right"] / totals["n"]) if totals["n"] else 0,
        "can_panel": request.user.is_staff,
        "premium_until": getattr(plans.active_subscription(request.user), "ends_at", None),
        "is_premium": plans.is_premium(request.user), "exams_left": plans.exams_left(request.user) or 0,
        "mine": Question.objects.filter(author=request.user).count() if request.user.is_staff else 0,
        "drafts": Question.objects.filter(status=Question.DRAFT).count() if roles.can_approve(request.user) else 0})



@login_required(login_url="account_login")
def username_check(request):
    """Live availability hint for the profile's username field."""
    from django.contrib.auth.validators import UnicodeUsernameValidator
    from django.core.exceptions import ValidationError
    from .forms import username_taken
    name = request.GET.get("u", "").strip()
    try:
        if not name:
            raise ValidationError("empty")
        UnicodeUsernameValidator()(name)
    except ValidationError:
        return JsonResponse({"ok": False, "msg": tr("ইউজারনেম সঠিক নয়।")})
    if username_taken(name, request.user):
        return JsonResponse({"ok": False, "msg": tr("এই ইউজারনেম আগেই নেওয়া হয়েছে।")})
    return JsonResponse({"ok": True, "msg": tr("ইউজারনেমটি পাওয়া যাবে।")})


def premium(request):
    """Plans page: Free vs Premium, and the payment form (bKash / Nagad / Rocket + transaction id)."""
    user = request.user
    form = PaymentForm(request.POST or None, request.FILES or None)
    if request.method == "POST":
        if not user.is_authenticated:
            return redirect_to_login(request.get_full_path(), "account_login")
        if form.is_valid():
            sub = form.save(commit=False)
            sub.user, sub.amount = user, plans.PRICE
            sub.save()
            f = form.cleaned_data["proof"]
            PaymentProof.objects.create(subscription=sub, data=f.read(), content_type=f.detected_type,
                                        filename=f.name[:120])
            messages.success(request, tr("পেমেন্ট জমা হয়েছে। যাচাই শেষ হলেই প্রিমিয়াম চালু হবে।"))
            return redirect("exam_premium")
    mine = list(user.subscriptions.all()[:5]) if user.is_authenticated else []
    return render(request, "exams/premium.html", {
        "form": form, "price": plans.PRICE, "per_month": round(plans.PRICE / 12), "free_exams": plans.FREE_EXAMS_PER_WEEK, "free_questions": plans.FREE_QUESTIONS, "free_exams_month": plans.FREE_EXAMS_PER_MONTH,
        "active": plans.active_subscription(user), "pending": any(s.status == "pending" for s in mine),
        "mine": mine, "number": plans.pay_number()})


def set_language(request, code):
    """Remember the interface language, then go back to where the visitor was."""
    from django.utils.http import url_has_allowed_host_and_scheme
    back = request.META.get("HTTP_REFERER", "")
    if not url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}):
        back = reverse("exam_home")
    response = redirect(back)
    if code in ("bn", "en"):
        response.set_cookie("lang", code, max_age=60 * 60 * 24 * 365, samesite="Lax")
    return response
