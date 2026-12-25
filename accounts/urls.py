from django.urls import path

from . import views

app_name = "accounts"

urlpatterns = [
    path("register/", views.register_view, name="register"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("students/", views.student_list_view, name="student_list"),
    path("students/create/", views.student_create_view, name="student_create"),
]
