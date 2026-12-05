from django.conf import settings


def layout(request):
    """Sign-in and sign-up pages wear the website, or the exam app when the student is heading into /exam/."""
    is_web = not (request.GET.get("next") or request.POST.get("next") or "").startswith("/exam/")
    return {"is_web": is_web, "auth_base": "web/base.html" if is_web else "exams/base.html", "EXAM_URL": settings.EXAM_URL}
