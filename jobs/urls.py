from django.urls import path

from . import application_views as apps
from . import views

app_name = "jobs"

urlpatterns = [
    path("jobs/", views.browse, name="browse"),
    path("jobs/mine/", views.mine, name="mine"),
    path("jobs/new/<int:requirement_id>/", views.new, name="new"),
    path("jobs/<int:pk>/", views.detail, name="detail"),
    path("jobs/<int:pk>/edit/", views.edit, name="edit"),
    path("jobs/<int:pk>/close/", views.close, name="close"),
    path("jobs/<int:pk>/cancel/", views.cancel, name="cancel"),
    path("manage/vacancies/", views.manage_list, name="manage_list"),
    path("manage/applications/", apps.manage_applications, name="manage_applications"),
    path("jobs/applications/", apps.my_applications, name="applications"),
    path("jobs/work/", apps.my_work, name="work"),
    path("jobs/workers/", apps.workers, name="workers"),
    path("jobs/<int:pk>/applicants/", apps.applicants, name="applicants"),
    path("jobs/applications/<int:pk>/withdraw/", apps.respond, {"action": "withdraw"}, name="withdraw"),
    path("jobs/applications/<int:pk>/accept/", apps.respond, {"action": "accept"}, name="accept"),
    path("jobs/applications/<int:pk>/decline/", apps.respond, {"action": "decline"}, name="decline"),
    path("jobs/applications/<int:pk>/shortlist/", apps.decide, {"action": "shortlist"}, name="shortlist"),
    path("jobs/applications/<int:pk>/reject/", apps.decide, {"action": "reject"}, name="reject"),
    path("jobs/applications/<int:pk>/offer/", apps.decide, {"action": "offer"}, name="offer"),
    path("jobs/applications/<int:pk>/revoke/", apps.decide, {"action": "revoke"}, name="revoke"),
    path("jobs/engagements/<int:pk>/complete/", apps.end_engagement, {"action": "complete"}, name="complete"),
    path("jobs/engagements/<int:pk>/terminate/", apps.end_engagement, {"action": "terminate"}, name="terminate"),
]
