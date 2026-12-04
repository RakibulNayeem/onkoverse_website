from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="web_home"),
    path("go/exam/", views.exam, name="web_exam"),
    path("sso/login/", views.sso_login, name="web_sso_login"),
]
