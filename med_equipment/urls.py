from django.urls import path

from . import views

app_name = "med_equipment"
urlpatterns = [
    path("", views.home, name="home"),
    path("new/", views.new, name="new"),
    path("export/period/", views.export_period, name="export_period"),
    path("export/<slug:kind>/", views.export, name="export"),
    path("setup/", views.setup, name="setup"),
    path("<uuid:equipment_id>/", views.detail, name="detail"),
    path("<uuid:equipment_id>/edit/", views.edit, name="edit"),
    path("<uuid:equipment_id>/plans/<uuid:plan_id>/", views.plan_action, name="plan_action"),
    path("<uuid:equipment_id>/costs/<uuid:cost_id>/retry/", views.cost_retry, name="cost_retry"),
    path("<uuid:equipment_id>/open-order/", views.open_order, name="open_order"),
    path("<uuid:equipment_id>/retire/", views.retire, name="retire"),
    path("<uuid:equipment_id>/<slug:name>/", views.action, name="action"),
    path("orders/<uuid:order_id>/", views.order, name="order"),
    path("files/<slug:target>/<uuid:record_id>/<uuid:attachment_id>/", views.attachment, name="attachment"),
]
