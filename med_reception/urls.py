from django.urls import path

from . import views

app_name = "med_reception"
urlpatterns = [
    path("", views.home, name="home"),
    path("setup/", views.setup, name="setup"),
    path("settings/", views.settings_view, name="settings"),
    path("settings/devices/", views.settings_devices, name="settings_devices"),
    path("settings/devices/new/", views.settings_device_new, name="settings_device_new"),
    path("devices/", views.devices, name="devices"),
    path("settings/devices/<uuid:device_id>/revoke/", views.revoke, name="revoke"),
    path("devices/link/", views.link_sending, name="link-sending"),
    path("appointments/<uuid:appointment_id>/call/", views.call, name="call"),
]
