from django.urls import path

from . import views

app_name = "med_prescription"
urlpatterns = [
    path("setup/", views.setup, name="setup"),
    path("charts/<uuid:chart_id>/new/", views.start, name="start"),
    path("favorites/", views.favorite_list, name="favorites"),
    path("renewals/", views.renewals, name="renewals"),
    path("<uuid:prescription_id>/", views.edit, name="edit"),
    path("<uuid:prescription_id>/issue/", views.issue, name="issue"),
    path("<uuid:prescription_id>/share/", views.share, name="share"),
    path("<uuid:prescription_id>/revoke-link/", views.revoke_link, name="revoke_link"),
]
