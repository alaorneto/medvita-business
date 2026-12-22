from django.urls import path

from . import views

app_name = "med_payout"
urlpatterns = [
    path("", views.home, name="home"),
    path("close/", views.close, name="close"),
    path("close/<str:start>/<str:end>/<str:due>/", views.close_preview, name="close_preview"),
    path("rules/", views.rules_page, name="rules"),
    path("rules/<uuid:rule_id>/end/", views.end_rule, name="end_rule"),
    path("setup/", views.setup, name="setup"),
    path("closings/<uuid:closing_id>/", views.closing, name="closing"),
    path("closings/<uuid:closing_id>/<uuid:settlement_id>/retry/", views.retry, name="retry"),
    path("mine/", views.mine, name="mine"),
    path("mine/open/", views.mine_open, name="mine_open"),
    path("mine/<uuid:statement_id>/", views.statement, name="statement"),
]
