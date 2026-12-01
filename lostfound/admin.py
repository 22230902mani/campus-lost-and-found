"""Django Admin registrations for Campus Lost & Found."""
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import (
    AuditEntry,
    Claim,
    CustodyRecord,
    DisposalRecord,
    Item,
    ItemCategory,
    Location,
    MatchSuggestion,
    PrivateDetail,
    User,
    VerificationChallenge,
)


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    fieldsets = BaseUserAdmin.fieldsets + (
        ('Campus RBAC', {'fields': ('role', 'campus_id', 'phone')}),
    )
    list_display = ('username', 'email', 'role', 'campus_id', 'is_staff')
    list_filter = ('role', 'is_staff')


admin.site.register(ItemCategory)
admin.site.register(Location)
admin.site.register(Item)
admin.site.register(PrivateDetail)
admin.site.register(MatchSuggestion)
admin.site.register(Claim)
admin.site.register(VerificationChallenge)
admin.site.register(CustodyRecord)
admin.site.register(DisposalRecord)
admin.site.register(AuditEntry)
