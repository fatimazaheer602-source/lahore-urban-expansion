from django.conf import settings
from django.contrib.gis.db import models


class AuditEvent(models.Model):
    """Who did what, when, to which record, and why.

    The table is append-only. A row-level security policy (geodata migration 0002)
    lets the application insert rows but never update or delete them, and only
    administrators can read them, because an audit log reveals who worked where.

    For spatial records the geometry before and after is kept: an attribute log
    alone cannot show that a point moved.
    """

    timestamp = models.DateTimeField(db_index=True)
    # No database foreign key: deleting a user must never rewrite or block the audit trail.
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.DO_NOTHING,
        db_constraint=False,
        related_name="+",
    )
    actor_username = models.CharField(max_length=150, blank=True)
    action = models.CharField(max_length=64, db_index=True)
    target_type = models.CharField(max_length=64, blank=True)
    target_id = models.CharField(max_length=64, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    reason = models.TextField(blank=True)
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    geom_before = models.GeometryField(srid=4326, null=True, blank=True)
    geom_after = models.GeometryField(srid=4326, null=True, blank=True)

    class Meta:
        ordering = ["-timestamp"]
        default_permissions = ("view",)

    def __str__(self):
        return f"{self.timestamp:%Y-%m-%d %H:%M} {self.actor_username or 'anonymous'} {self.action}"
