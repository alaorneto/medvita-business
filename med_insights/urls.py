from django.urls import path

from . import views

app_name = "med_insights"
urlpatterns = [
    path("", views.home, name="home"),
    path("export.csv", views.export, name="export"),
    path("import/", views.import_history, name="import"),
    path("goals/", views.goals, name="goals"),
    path("goals/<uuid:goal_id>/", views.goal_state, name="goal_state"),
    path("setup/", views.setup, name="setup"),
]
