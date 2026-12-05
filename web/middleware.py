from django.conf import settings
from django.http import HttpResponseRedirect

# Paths that are the same on every host; everything else on a retired exam host lives under /exam/ now.
_SHARED = ("/exam/", "/accounts/", "/panel/", "/django-admin/", "/static/")


class ExamHostMiddleware:
    """Send retired addresses to the current one: separate exam hosts (settings.LEGACY_HOSTS, such as
    ongkoverseexam.vercel.app) go to the same page under SITE_URL/exam/, and old website hosts
    (settings.LEGACY_SITE_HOSTS) go to the same page on SITE_URL."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        host = request.get_host().split(":")[0].lower()
        qs = request.META.get("QUERY_STRING")
        suffix = f"?{qs}" if qs else ""
        if host in settings.LEGACY_SITE_HOSTS:
            return HttpResponseRedirect(settings.SITE_URL + request.path + suffix)
        if host in settings.LEGACY_HOSTS:
            path = request.path if request.path.startswith(_SHARED) else "/exam" + request.path
            return HttpResponseRedirect(settings.SITE_URL + path + suffix)
        return self.get_response(request)
