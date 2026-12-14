import json

from django.db import connection
from django.utils import timezone


def _client_ip(request):
    if request is None:
        return None
    return request.META.get("REMOTE_ADDR")


def record(
    action: str,
    *,
    request=None,
    actor=None,
    target=None,
    before=None,
    after=None,
    geom_before=None,
    geom_after=None,
    reason: str = "",
):
    """Append one audit event.

    Written with a plain INSERT (no RETURNING) because the row-level security policy
    lets every role insert audit rows but only administrators read them, and
    PostgreSQL applies read policies to rows returned by RETURNING.
    """
    if actor is None and request is not None and getattr(request.user, "is_authenticated", False):
        actor = request.user
    target_type = target._meta.label if target is not None else ""
    target_id = str(target.pk) if target is not None else ""
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO audit_auditevent
              (timestamp, actor_id, actor_username, action, target_type, target_id,
               ip_address, reason, before, after, geom_before, geom_after)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb,
                    ST_GeomFromEWKT(%s), ST_GeomFromEWKT(%s))
            """,
            [
                timezone.now(),
                actor.pk if actor is not None else None,
                actor.get_username() if actor is not None else "",
                action,
                target_type,
                target_id,
                _client_ip(request),
                reason or "",
                json.dumps(before, default=str) if before is not None else None,
                json.dumps(after, default=str) if after is not None else None,
                geom_before.ewkt if geom_before is not None else None,
                geom_after.ewkt if geom_after is not None else None,
            ],
        )
