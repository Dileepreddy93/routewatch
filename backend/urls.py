from django.urls import path

from .views import health, index, plan

urlpatterns = [
    path("", index),
    path("api/health", health),
    path("api/plan", plan),
    path("api/plan/", plan),
]
