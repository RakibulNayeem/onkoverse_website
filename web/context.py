from urllib.parse import urlparse

from django.conf import settings


def layout(request):
    """Sign-in and sign-up pages wear the website on the website's address and the exam app on the
    exam address (or when the student is heading into /exam/), so both show the same card."""
    exam_host = request.get_host().split(":")[0].lower() == urlparse(settings.EXAM_URL).hostname
    heading_to_exam = (request.GET.get("next") or request.POST.get("next") or "").startswith("/exam/")
    is_web = not (exam_host or heading_to_exam)
    return {"is_web": is_web, "auth_base": "web/base.html" if is_web else "exams/base.html", "EXAM_URL": settings.EXAM_URL}
