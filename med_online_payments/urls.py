from django.urls import path

from . import views

app_name = "med_online_payments"
urlpatterns = [
    path("setup/", views.setup, name="setup"),
    # Configurações › Pagamento online: the validity and installments, and how to connect Mercado Pago.
    path("settings/", views.settings, name="settings"),
    path("charges/<uuid:charge_id>/links/", views.link_create, name="link_create"),
    path("links/<uuid:link_id>/cancel/", views.link_cancel, name="link_cancel"),
    # The Point terminal (#115): send the balance of a charge, or cancel it.
    path("charges/<uuid:charge_id>/terminal/", views.terminal_send, name="terminal_send"),
    path("terminal/<uuid:terminal_charge_id>/cancel/", views.terminal_cancel, name="terminal_cancel"),
    # Gestão › Conciliação bancária (#116): the OFX against the ledger, one ledger account at a time.
    path("conciliacao/", views.reconciliation, name="reconciliation"),
    path("conciliacao/<uuid:line_id>/", views.bank_line_decide, name="bank_line_decide"),
]
