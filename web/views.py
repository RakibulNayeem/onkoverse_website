from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from exams.forms import AcademicForm
from exams.models import Profile


def _academic_missing(prof):
    return not prof.level or not prof.batch_year or (prof.uses_division and not prof.division)


def home(request):
    ctx = {"exam_url": settings.EXAM_URL}
    if request.user.is_authenticated:
        prof, _ = Profile.objects.get_or_create(user=request.user)
        if _academic_missing(prof):
            ctx["academic_form"] = AcademicForm(instance=prof)
    return render(request, "web/home.html", ctx)


@login_required(login_url="account_login")
@require_POST
def academic(request):
    """Save class, department and batch year; the exam site reads the same profile."""
    prof, _ = Profile.objects.get_or_create(user=request.user)
    form = AcademicForm(request.POST, instance=prof)
    if form.is_valid():
        form.save()
    return redirect("web_home")
