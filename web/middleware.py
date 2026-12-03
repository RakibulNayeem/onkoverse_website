from django.conf import settings
from django.http import HttpResponsePermanentRedirect

# Paths that are the same on every host; everything else on an old exam host lives under /exam/ now.
_SHARED = ("/exam/", "/accounts/", "/panel/", "/django-admin/", "/static/")


class LegacyHostRedirectMiddleware:
    """Send visitors on the old exam addresses (settings.LEGACY_HOSTS) to the same page on SITE_URL.

    The exam app used to be served at the root of its own domain, so /bank/ there is /exam/bank/ here.
    One address for everything is what lets the website and the exam app share one login cookie."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        host = request.get_host().split(":")[0].lower()
        if host in settings.LEGACY_HOSTS:
            path = request.path
            if not path.startswith(_SHARED):
                path = "/exam" + path
            qs = request.META.get("QUERY_STRING")
            return HttpResponsePermanentRedirect(settings.SITE_URL + path + (f"?{qs}" if qs else ""))
        return self.get_response(request)
