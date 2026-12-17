from django.urls import path

from . import views

app_name = "med_prescription"
urlpatterns = [
    path("setup/", views.setup, name="setup"),
    path("charts/<uuid:chart_id>/new/", views.start, name="start"),
    path("<uuid:prescription_id>/", views.edit, name="edit"),
    path("<uuid:prescription_id>/issue/", views.issue, name="issue"),
]
