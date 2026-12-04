from django.conf import settings
from django.shortcuts import render


def home(request):
    return render(request, "web/home.html", {"exam_url": settings.EXAM_URL})
