from django.urls import path

from . import views

app_name = "feedback"

urlpatterns = [
    path("feedback/", views.mine, name="mine"),
    path("feedback/rate/<str:kind>/<int:pk>/", views.rate, name="rate"),
    path("feedback/complain/<str:kind>/<int:pk>/", views.complain, name="complain"),
    path("manage/complaints/", views.manage_complaints, name="manage_complaints"),
    path("manage/complaints/<int:pk>/", views.manage_complaint, name="manage_complaint"),
    path("manage/ratings/", views.manage_ratings, name="manage_ratings"),
    path("manage/ratings/<int:pk>/hide/", views.hide, name="hide"),
]
