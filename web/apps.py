from django.apps import AppConfig


class WebConfig(AppConfig):
    """The public OngkoVerse homepage. Shares the user accounts with the exam app."""
    default_auto_field = "django.db.models.BigAutoField"
    name = "web"
