from django.urls import path

from console import views
from fitness.internal_views import exercise_import_apply, exercise_import_check, exercise_import_page

urlpatterns = [
    path('', views.overview, name='internal-dashboard'),
    path('analytics/growth/', views.growth, name='console-growth'),
    path('analytics/adoption/', views.adoption, name='console-adoption'),
    path('analytics/usage/', views.usage, name='console-usage'),
    path('users/', views.users, name='console-users'),
    path('users/<int:user_id>/', views.user_detail, name='console-user'),
    path('users/<int:user_id>/action/', views.user_action, name='console-user-action'),
    path('plans/', views.plans, name='console-plans'),
    path('squads/', views.squads, name='console-squads'),
    path('squads/action/', views.squad_action, name='console-squad-action'),
    path('inbox/feedback/', views.feedback, name='console-feedback'),
    path('inbox/feedback/action/', views.feedback_action, name='console-feedback-action'),
    path('inbox/reports/', views.reports, name='console-reports'),
    path('inbox/reports/<int:report_id>/action/', views.report_action, name='console-report-action'),
    path('inbox/uninstalls/', views.uninstalls, name='console-uninstalls'),
    path('comms/', views.comms, name='console-comms'),
    path('badges/', views.badges, name='console-badges'),
    path('flags/', views.flags, name='console-flags'),
    path('flags/action/', views.flag_action, name='console-flag-action'),
    path('errors/', views.errors, name='console-errors'),
    path('errors/action/', views.error_action, name='console-error-action'),
    path('jobs/', views.jobs, name='console-jobs'),
    path('jobs/action/', views.job_action, name='console-job-action'),
    path('audit/', views.audit, name='console-audit'),
    path('exercises/', exercise_import_page, name='internal-exercises'),
    path('exercises/check/', exercise_import_check, name='internal-exercises-check'),
    path('exercises/apply/<str:token>/', exercise_import_apply, name='internal-exercises-apply'),
]
