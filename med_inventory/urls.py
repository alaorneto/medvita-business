from django.urls import path

from . import views

app_name = "med_inventory"
urlpatterns = [
    path("", views.home, name="home"),
    path("counter/", views.home, name="counter"),
    path("setup/", views.setup, name="setup"),
    path("catalog/", views.catalog, name="catalog"),
    path("purchase/", views.purchase, name="purchase"),
    path("adjustment/", views.adjustment, name="adjustment"),
    path("movements/", views.movements, name="movements"),
    path("counts/", views.counts, name="counts"),
    path("counts/<uuid:count_id>/", views.count, name="count"),
    path("counts/<uuid:count_id>/close/", views.close_count, name="close_count"),
]
