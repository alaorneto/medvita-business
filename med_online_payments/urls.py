from django.urls import path

from . import views

app_name = "med_online_payments"
urlpatterns = [
    path("setup/", views.setup, name="setup"),
    # Configurações › Pagamento online: the validity and installments, and how to connect Mercado Pago.
    path("settings/", views.settings, name="settings"),
    path("charges/<uuid:charge_id>/links/", views.link_create, name="link_create"),
    path("links/<uuid:link_id>/cancel/", views.link_cancel, name="link_cancel"),
]
