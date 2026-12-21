from django.urls import path

from . import views

app_name = "med_packages"
urlpatterns = [
    path("", views.home, name="home"),
    path("setup/", views.setup, name="setup"),
    path("products/<uuid:product_id>/active/", views.toggle_product, name="toggle_product"),
    path("patients/<uuid:patient_id>/", views.patient, name="patient"),
    path("patients/<uuid:patient_id>/quotes/new/", views.new_quote, name="new_quote"),
    path("quotes/<uuid:quote_id>/", views.quote, name="quote"),
]
