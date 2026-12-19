from django.contrib.admin import AdminSite

from .models import User


class ZadachnikAdminSite(AdminSite):
    def has_permission(self, request):
        return super().has_permission(request) and request.user.role == User.Role.ADMIN


admin_site = ZadachnikAdminSite()
