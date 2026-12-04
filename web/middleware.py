from urllib.parse import urlparse

from django.conf import settings
from django.http import HttpResponseRedirect

# Paths that are the same on every host; everything else on a retired exam host lives under /exam/ now.
_SHARED = ("/exam/", "/accounts/", "/panel/", "/django-admin/", "/static/")


class ExamHostMiddleware:
    """Make the exam address open the exam app: its root goes to /exam/, and retired exam
    addresses (settings.LEGACY_HOSTS) go to the same page on settings.EXAM_URL."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        host = request.get_host().split(":")[0].lower()
        qs = request.META.get("QUERY_STRING")
        suffix = f"?{qs}" if qs else ""
        if host in settings.LEGACY_HOSTS:
            path = request.path if request.path.startswith(_SHARED) else "/exam" + request.path
            return HttpResponseRedirect(settings.EXAM_URL + path + suffix)
        if host == urlparse(settings.EXAM_URL).hostname and request.path == "/":
            return HttpResponseRedirect("/exam/" + suffix)
        return self.get_response(request)
