from django.contrib.admin import AdminSite

from .access import AccessAction, AccessDenied, require_access


class ZadachnikAdminSite(AdminSite):
    def has_permission(self, request):
        if not super().has_permission(request):
            return False
        try:
            require_access(request.user, AccessAction.ADMIN_SITE)
        except AccessDenied:
            return False
        return True


admin_site = ZadachnikAdminSite()
