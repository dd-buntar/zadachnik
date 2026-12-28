from django.urls import path

from . import views

app_name = "bank"
urlpatterns = [
    path("", views.task_list, name="task_list"),
    path("<int:pk>/", views.task_detail, name="task_detail"),
    path("<int:pk>/image/<slug:slot>/", views.task_image, name="task_image"),
]
