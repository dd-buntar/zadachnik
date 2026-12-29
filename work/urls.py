from django.urls import path

from . import views


app_name = "work"
urlpatterns = [
    path("templates/<int:template_id>/issue/", views.issue_template, name="issue_template"),
]
