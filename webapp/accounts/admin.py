from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.gis.admin import GISModelAdmin

from audit.log import record

from .models import TOTPDevice, User, WorkZone
from .roles import role_of


@admin.register(WorkZone)
class WorkZoneAdmin(GISModelAdmin):
    list_display = ("name", "member_count")
    search_fields = ("name",)

    @admin.display(description="Members")
    def member_count(self, obj):
        return obj.members.count()


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ("username", "email", "role_name", "work_zone", "is_active", "last_login")
    list_filter = ("groups", "work_zone", "is_active")
    readonly_fields = ("token_version", "last_login", "date_joined")
    fieldsets = BaseUserAdmin.fieldsets + (("Access", {"fields": ("work_zone", "token_version")}),)
    actions = ["revoke_api_tokens", "deactivate"]

    @admin.display(description="Role")
    def role_name(self, obj):
        return role_of(obj)

    def save_related(self, request, form, formsets, change):
        before = role_of(form.instance) if change else "none"
        before_zone = form.initial.get("work_zone")
        super().save_related(request, form, formsets, change)
        user = form.instance
        if hasattr(user, "_role_cache"):
            del user._role_cache
        after = role_of(user)
        # Administrators need staff status for this admin site; nobody else gets it.
        should_be_staff = after == "admin"
        if user.is_staff != should_be_staff:
            user.is_staff = should_be_staff
            user.save(update_fields=["is_staff"])
        if before != after or before_zone != user.work_zone_id:
            record(
                "account.access_changed",
                request=request,
                target=user,
                before={"role": before, "work_zone": before_zone},
                after={"role": after, "work_zone": user.work_zone_id},
            )

    @admin.action(description="Revoke all API tokens")
    def revoke_api_tokens(self, request, queryset):
        for user in queryset:
            user.token_version += 1
            user.save(update_fields=["token_version"])
            record("auth.tokens_revoked", request=request, target=user)

    @admin.action(description="Deactivate (keeps the audit trail; prefer this to deleting)")
    def deactivate(self, request, queryset):
        for user in queryset:
            user.is_active = False
            user.save(update_fields=["is_active"])
            record("account.deactivated", request=request, target=user)


@admin.register(TOTPDevice)
class TOTPDeviceAdmin(admin.ModelAdmin):
    list_display = ("user", "confirmed", "created_at")
    exclude = ("secret",)
    readonly_fields = ("user", "confirmed", "created_at", "last_used_step")
