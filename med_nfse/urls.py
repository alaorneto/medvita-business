from django.urls import path

from . import views

app_name = "med_nfse"
urlpatterns = [
    path("", views.home, name="home"),
    path("review/", views.review, name="review"),
    path("invoices/<uuid:invoice_id>/danfse/", views.danfse, name="danfse"),
    path("invoices/<uuid:invoice_id>/replace/", views.replace, name="replace"),
    path("invoices/<uuid:invoice_id>/<slug:action>/", views.invoice_action, name="invoice_action"),
    path("report/", views.report, name="report"),
    path("setup/", views.setup, name="setup"),
    # Configurações › NFS-e: the emitter's registration.
    path("settings/", views.settings, name="settings"),
]
