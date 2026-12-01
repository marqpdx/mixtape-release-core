# livewire/api/urls.py

from django.urls import path

from livewire.api.views import exchange_ws_for_service_token, livewire_token


# base path: api/livewire/

from accounts.realtime_security import livewire_session, livewire_room

urlpatterns = [
    path("room", livewire_room, name="livewire-room"),
    path("session", livewire_session, name="livewire-session"),

    path("token", livewire_token, name="livewire-token"),
    path("exchange", exchange_ws_for_service_token, name="exchange-ws-for-service-token"),

]
