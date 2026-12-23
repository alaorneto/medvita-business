from django.urls import path

from . import views

app_name = "med_health_receipt"
urlpatterns = [
    path("", views.home, name="home"),
    path("review/", views.review, name="review"),
    path("receipts/<uuid:receipt_id>/number/", views.issue, name="issue"),
    path("receipts/<uuid:receipt_id>/<slug:action>/", views.receipt_action, name="receipt_action"),
    path("batch/", views.batch, name="batch"),
    path("batch/undo/", views.batch_undo, name="batch_undo"),
    path("batch/return/", views.batch_return, name="batch_return"),
    path("report/", views.report, name="report"),
    path("report/csv/", views.report_csv, name="report_csv"),
    path("setup/", views.setup, name="setup"),
    # Configuração › Financeiro e notas › Recibos de saúde: the screen of the manifest leads to the professionals' settings.
    path("settings/", views.settings, name="settings"),
    path("settings/professionals/", views.settings_professionals, name="settings_professionals"),
    path(
        "settings/professionals/<uuid:professional_id>/",
        views.settings_professional,
        name="settings_professional",
    ),
]
