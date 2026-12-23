# commons/api/urls.py

from django.urls import path

from . import views
from .lens_views import AreaLensView
from .shopfront_views import ShopfrontView
from .counter_views import CounterCatalogView

urlpatterns = [
    path('groups/<slug:slug>/catalog', CounterCatalogView.as_view(), name='commons-counter-catalog'),
    path('shopfronts/<slug:slug>', ShopfrontView.as_view(), name='commons-shopfront'),
    path('lens', AreaLensView.as_view(), name='commons-area-lens'),
    # CommonsItem CRUD
    path("items", views.CommonsItemListCreateView.as_view(), name="commons-list-create"),
    path("items/<uuid:pk>", views.CommonsItemDetailView.as_view(), name="commons-detail"),

    # Filaments
    path("items/<uuid:pk>/filaments", views.FilamentListCreateView.as_view(), name="commons-filaments"),
    path("filaments/<uuid:pk>", views.FilamentDeleteView.as_view(), name="filament-delete"),
]
