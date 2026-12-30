from django.urls import path

from . import views

app_name = "workspace"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("leads/", views.leads, name="leads"),
    path("leads/<int:pk>/", views.lead_detail, name="lead_detail"),
    path("follow-ups/", views.follow_ups, name="follow_ups"),
    path("follow-ups/complete/", views.follow_up_complete, name="follow_up_complete"),
    path("follow-ups/alarms/", views.alarms, name="alarms"),
    path("activity/", views.activity, name="activity"),
    path("performance/", views.performance, name="performance"),
    path("downloads/", views.downloads, name="downloads"),
    path("downloads/<slug:key>/", views.download, name="download"),
    path("settings/", views.settings, name="settings"),
]
