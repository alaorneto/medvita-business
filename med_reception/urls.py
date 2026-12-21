from django.urls import path

from . import views

app_name = "med_reception"
urlpatterns = [
    path("", views.home, name="home"),
    path("setup/", views.setup, name="setup"),
    path("devices/", views.devices, name="devices"),
    path("devices/<uuid:device_id>/revoke/", views.revoke, name="revoke"),
    path("devices/link/", views.link_sending, name="link-sending"),
    path("appointments/<uuid:appointment_id>/call/", views.call, name="call"),
]
