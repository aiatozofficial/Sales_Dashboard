from django.urls import path

from . import views, views_leads, views_people, views_reports

app_name = "panel"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("updates/", views.updates, name="updates"),
    path("updates/list/", views.updates_list, name="updates_list"),
    path("activity/", views.activity, name="activity"),
    path("follow-ups/", views.follow_ups, name="follow_ups"),
    path("follow-ups/complete/", views.follow_up_complete, name="follow_up_complete"),
    path("analytics/", views.advanced_analytics, name="analytics"),
    path("performance/", views.performance, name="performance"),
    path("productivity/", views.productivity_team, name="productivity"),
    path("productivity/<int:pk>/", views.productivity_person, name="productivity_person"),
    path("audit/", views.audit_log, name="audit_log"),
    path("settings/", views.settings, name="settings"),
    # People
    path("employees/", views_people.employees, name="employees"),
    path("employees/new/", views_people.employee_create, name="employee_create"),
    path("employees/<int:pk>/", views_people.employee_detail, name="employee_detail"),
    path("employees/<int:pk>/edit/", views_people.employee_edit, name="employee_edit"),
    path("employees/<int:pk>/release-leads/", views_people.employee_release, name="employee_release"),
    path("administrators/", views_people.administrators, name="administrators"),
    path("administrators/new/", views_people.administrator_create, name="administrator_create"),
    path("administrators/<int:pk>/edit/", views_people.administrator_edit, name="administrator_edit"),
    path("accounts/<int:pk>/status/", views_people.account_status, name="account_status"),
    path("accounts/<int:pk>/password/", views_people.account_password, name="account_password"),
    path("accounts/<int:pk>/password/status/", views_people.account_password_status, name="account_password_status"),
    path("accounts/<int:pk>/reset-password/", views_people.account_reset, name="account_reset"),
    # Leads
    path("leads/", views_leads.leads, name="leads"),
    path("leads/new/", views_leads.lead_create, name="lead_create"),
    path("leads/export/", views_leads.lead_export, name="lead_export"),
    path("leads/assign/", views_leads.lead_assign, name="lead_assign"),
    path("leads/remove/", views_leads.lead_remove, name="lead_remove"),
    path("leads/<int:pk>/", views_leads.lead_detail, name="lead_detail"),
    path("leads/<int:pk>/edit/", views_leads.lead_edit, name="lead_edit"),
    path("distribution/", views_leads.distribution, name="distribution"),
    path("distribution/manual/", views_leads.distribution_manual, name="distribution_manual"),
    path("imports/", views_leads.imports, name="imports"),
    path("imports/new/", views_leads.import_upload, name="import_upload"),
    path("imports/template/", views_leads.import_template, name="import_template"),
    path("imports/removed/", views_leads.import_removed, name="import_removed"),
    path("imports/<int:pk>/", views_leads.import_detail, name="import_detail"),
    path("imports/<int:pk>/columns/", views_leads.import_mapping, name="import_mapping"),
    path("imports/<int:pk>/confirm/", views_leads.import_confirm, name="import_confirm"),
    path("imports/<int:pk>/cancel/", views_leads.import_cancel, name="import_cancel"),
    path("imports/<int:pk>/remove/", views_leads.import_remove, name="import_remove"),
    path("imports/<int:pk>/errors/", views_leads.import_errors, name="import_errors"),
    # Reports
    path("reports/", views_reports.reports, name="reports"),
    path("reports/excel-workbook/", views_reports.excel_workbook, name="report_excel_workbook"),
    path("reports/<slug:key>/", views_reports.report, name="report"),
    path("reports/<slug:key>/download/", views_reports.download, name="report_download"),
]
