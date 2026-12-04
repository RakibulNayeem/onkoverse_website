from django.conf import settings
from django.contrib.auth import get_user_model, login
from django.core import signing
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.utils.http import url_has_allowed_host_and_scheme, urlencode

_SALT = "web.sso"
_MAX_AGE = 30  # seconds the hand-off link stays valid


def home(request):
    return render(request, "web/home.html")


def exam(request):
    """The website's Exam tab. Cookies don't cross domains, so a signed-in student is handed to the
    exam address with a short-lived signed token that /sso/login/ there turns into a session."""
    if not request.user.is_authenticated:
        return HttpResponseRedirect(settings.EXAM_URL + "/exam/")
    token = signing.dumps(request.user.pk, salt=_SALT)
    return HttpResponseRedirect(f"{settings.EXAM_URL}/sso/login/?{urlencode({'t': token})}")


def sso_login(request):
    """Exam side of the hand-off: sign the student in from a valid token, then open the exam app."""
    try:
        pk = signing.loads(request.GET.get("t", ""), salt=_SALT, max_age=_MAX_AGE)
        user = get_user_model().objects.get(pk=pk, is_active=True)
    except (signing.BadSignature, get_user_model().DoesNotExist):
        return HttpResponseRedirect("/exam/")
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    return HttpResponseRedirect("/exam/")
