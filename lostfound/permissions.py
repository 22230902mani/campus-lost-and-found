"""Role-Based Access Control (RBAC) permissions for DRF and Django views."""
from functools import wraps
from django.core.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission


class IsSecurityPersonnel(BasePermission):
    """Allows access only to Security Personnel or System Administrators."""

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_security)


class IsCampusOrSystemAdmin(BasePermission):
    """Allows access to Campus Administrators, System Administrators, or Security for oversight."""

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.can_view_admin_dashboard)


def security_required(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated or not request.user.is_security:
            raise PermissionDenied("Security Personnel role required.")
        return view_func(request, *args, **kwargs)
    return _wrapped


def admin_dashboard_required(view_func):
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated or not request.user.can_view_admin_dashboard:
            raise PermissionDenied("Administrator or Security role required.")
        return view_func(request, *args, **kwargs)
    return _wrapped
