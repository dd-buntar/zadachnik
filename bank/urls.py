from django.urls import path

from . import views

app_name = "bank"
urlpatterns = [
    path("", views.task_list, name="task_list"),
    path("templates/", views.template_list, name="template_list"),
    path("templates/new/", views.template_builder, name="template_create"),
    path("templates/<int:pk>/", views.template_builder, name="template_edit"),
    path("<int:pk>/", views.task_detail, name="task_detail"),
    path("<int:pk>/image/<slug:slot>/", views.task_image, name="task_image"),
]
