from django.urls import path

from . import views

app_name = "med_online_payments"
urlpatterns = [
    path("setup/", views.setup, name="setup"),
    # Configuração › Financeiro e notas › Pagamento online: the account at the provider and one form.
    # The first one is the screen of the settings menu, for who manages the apps; it leads to the page.
    path("settings/", views.settings, name="settings"),
    path("settings/account/", views.settings_account, name="settings_account"),
    path("charges/<uuid:charge_id>/links/", views.link_create, name="link_create"),
    path("links/<uuid:link_id>/cancel/", views.link_cancel, name="link_cancel"),
    # The Point terminal (#115): send the balance of a charge, or cancel it.
    path("charges/<uuid:charge_id>/terminal/", views.terminal_send, name="terminal_send"),
    path("terminal/<uuid:terminal_charge_id>/cancel/", views.terminal_cancel, name="terminal_cancel"),
    # Financeiro › Conciliação (#116, #231): the OFX against the ledger, one ledger account at a time.
    path("conciliacao/", views.reconciliation, name="reconciliation"),
    path("conciliacao/<uuid:line_id>/", views.bank_line_decide, name="bank_line_decide"),
]
