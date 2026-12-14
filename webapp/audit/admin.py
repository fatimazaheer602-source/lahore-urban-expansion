from django.contrib import admin
from django.contrib.gis.admin import GISModelAdmin

from .models import AuditEvent


@admin.register(AuditEvent)
class AuditEventAdmin(GISModelAdmin):
    list_display = ("timestamp", "actor_username", "action", "target_type", "target_id", "ip_address")
    list_filter = ("action", "target_type")
    search_fields = ("actor_username", "target_id", "reason")
    date_hierarchy = "timestamp"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
