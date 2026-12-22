from django.urls import path

from . import views

app_name = "med_packages"
urlpatterns = [
    path("", views.home, name="home"),
    # The same page in the menu of who only receives at the desk (Balcão).
    path("counter/", views.home, name="counter"),
    path("sell/", views.sell, name="sell"),
    path("setup/", views.setup, name="setup"),
    path("products/", views.products, name="products"),
    path("products/new/", views.new_product, name="new_product"),
    path("products/<uuid:product_id>/active/", views.toggle_product, name="toggle_product"),
    path("sold/<uuid:package_id>/cancel/", views.cancel_package, name="cancel_package"),
    path("memberships/<uuid:membership_id>/cancel/", views.cancel_membership, name="cancel_membership"),
    path("patients/<uuid:patient_id>/", views.patient, name="patient"),
    path("patients/<uuid:patient_id>/plan/", views.join, name="join"),
    path("patients/<uuid:patient_id>/quotes/new/", views.new_quote, name="new_quote"),
    path("quotes/", views.quotes, name="quotes"),
    path("quotes/new/", views.pick_quote_patient, name="pick_quote_patient"),
    path("quotes/<uuid:quote_id>/", views.quote, name="quote"),
    path("quotes/<uuid:quote_id>/cancel/", views.cancel_quote, name="cancel_quote"),
]
