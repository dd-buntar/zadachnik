from django.urls import path

from . import student_views, views


app_name = "work"
urlpatterns = [
    path("assignments/", views.teacher_assignment_list, name="teacher_assignment_list"),
    path("assignments/<int:assignment_id>/deadline/", views.teacher_change_deadline, name="teacher_change_deadline"),
    path("templates/<int:template_id>/issue/", views.issue_template, name="issue_template"),
    path("my/", student_views.student_assignment_list, name="student_assignment_list"),
    path("my/<int:assignment_id>/", student_views.student_assignment, name="student_assignment"),
    path("my/<int:assignment_id>/open/", student_views.student_assignment_open, name="student_assignment_open"),
    path("my/<int:assignment_id>/items/<int:position>/action/",
         student_views.student_answer_action, name="student_answer_action"),
    path("my/<int:assignment_id>/items/<int:position>/images/<slug:slot>/",
         student_views.student_item_image, name="student_item_image"),
]
