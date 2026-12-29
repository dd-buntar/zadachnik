from django.urls import include, path

from accounts import views as account_views
from accounts.admin import admin_site


urlpatterns = [
    path("", account_views.home, name="home"),
    path("accounts/", include("accounts.urls")),
    path("bank/", include("bank.urls")),
    path("work/", include("work.urls")),
    path("admin/", admin_site.urls),
]
