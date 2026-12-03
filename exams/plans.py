"""Free vs Premium. One place decides who is Premium and what Free is limited to."""
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

PRICE = 199                 # taka, for one year
DAYS = 365
FREE_EXAMS_PER_WEEK = 1
FREE_EXAMS_PER_MONTH = 3
FREE_QUESTIONS = 100        # per subject and question type (MCQ / CQ / SQ) on the Free plan


def active_subscription(user):
    if not user.is_authenticated:
        return None
    return user.subscriptions.filter(status="active", ends_at__gt=timezone.now()).order_by("-ends_at").first()


def is_premium(user):
    """Staff never hit the limits, so they can test every part of the site."""
    return bool(user.is_authenticated and (user.is_staff or active_subscription(user)))


def _left(user, limit, since):
    return max(0, limit - user.exams.filter(created__gte=since).count())


def week_left(user):
    return _left(user, FREE_EXAMS_PER_WEEK, timezone.now() - timedelta(days=7))


def month_left(user):
    start = timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return _left(user, FREE_EXAMS_PER_MONTH, start)


def exams_left(user):
    """Timed exams a Free student can still start: 1 per rolling week and 3 per calendar month,
    whichever runs out first (None = unlimited)."""
    if is_premium(user):
        return None
    return min(week_left(user), month_left(user))


def approve(sub):
    """Start (or extend, when already Premium) the year for a paid subscription."""
    now = timezone.now()
    current = active_subscription(sub.user)
    begin = current.ends_at if current and current.pk != sub.pk else now
    sub.status, sub.starts_at, sub.ends_at = "active", begin, begin + timedelta(days=DAYS)
    sub.save(update_fields=["status", "starts_at", "ends_at"])


def pay_number():
    return getattr(settings, "PAYMENT_NUMBER", "")


def free_question_ids(subject_ids):
    """The questions a Free student may practise: for each subject and question type, the first
    FREE_QUESTIONS taken in turn from every chapter, so the free set covers the whole syllabus.
    The set is fixed (lowest ids first in each chapter), so it does not change between pages."""
    from .models import Question
    rows = Question.objects.filter(subject_id__in=subject_ids, status=Question.APPROVED, reserved=False
                                   ).order_by("id").values_list("id", "subject_id", "qtype", "chapter_id")
    groups = {}
    for pk, subject, qtype, chapter in rows:
        groups.setdefault((subject, qtype), {}).setdefault(chapter, []).append(pk)
    free = set()
    for chapters in groups.values():
        queues = [list(reversed(ids)) for _, ids in sorted(chapters.items(), key=lambda c: min(c[1]))]
        picked = 0
        while picked < FREE_QUESTIONS and queues:
            for q in list(queues):
                free.add(q.pop())
                picked += 1
                if not q:
                    queues.remove(q)
                if picked == FREE_QUESTIONS:
                    break
    return free
