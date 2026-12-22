"""Serve generated demo media only under the explicit local demo profile."""

from django.conf import settings
from django.conf.urls.static import static
from mixtape.urls import urlpatterns as application_patterns

urlpatterns = [*application_patterns, *static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)]
