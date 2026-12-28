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

    def get_urls(self):
        # У служебного сайта нет публичных страниц объектов. Shortcut ищет их
        # напрямую через ContentType, минуя выборку зарегистрированного Admin.
        return [
            url for url in super().get_urls()
            if getattr(url, "name", None) != "view_on_site"
        ]


admin_site = ZadachnikAdminSite()
