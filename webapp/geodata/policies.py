"""Object-level authorization: on every request, for every object, may this user do this to this record?

Combines four models from the lecture:
  RBAC        role permissions (accounts/roles.py)
  ownership   interpreters change only their own labels
  spatial     interpreters label only points inside their work zone
  attribute   interpreters cannot see the map class or other labels until they submit their own

The same rules are repeated as PostgreSQL row-level security policies (defence in depth),
so a bug here, or a script that skips Django, still cannot write outside the rules.
"""
from django.conf import settings
from django.contrib.gis.db.models.functions import Transform

from accounts.roles import has_role, role_of

from .models import Interpretation, ReferencePoint


def points_visible_to(user):
    """Reference points a user may list."""
    qs = ReferencePoint.objects.all()
    if user.has_perm("geodata.review_points"):
        return qs
    if user.has_perm("geodata.label_points"):
        return points_in_zone(user)
    if user.has_perm("geodata.view_referencepoint"):
        return qs
    return qs.none()


def points_in_zone(user):
    if user.work_zone_id is None:
        return ReferencePoint.objects.none()
    return ReferencePoint.objects.filter(geom__within=user.work_zone.geom)


def can_label(user, point) -> tuple[bool, str]:
    if not user.has_perm("geodata.label_points"):
        return False, "Your role cannot label reference points."
    if point.is_resolved:
        return False, "This point is already resolved by a reviewer."
    if user.has_perm("geodata.review_points"):
        return True, ""
    if user.work_zone_id is None:
        return False, "You have no work zone assigned."
    if not points_in_zone(user).filter(pk=point.pk).exists():
        return False, "This point is outside your work zone."
    return True, ""


def has_submitted(user, point) -> bool:
    return Interpretation.objects.filter(point=point, interpreter=user).exists()


def can_see_map_class(user, point) -> bool:
    """Blind interpretation: the map's answer is hidden until you have given yours."""
    return user.has_perm("geodata.review_points") or has_submitted(user, point)


def interpretations_visible_to(user, point):
    qs = Interpretation.objects.filter(point=point).select_related("interpreter")
    if user.has_perm("geodata.view_all_interpretations"):
        return qs
    return qs.filter(interpreter=user)


def can_view_interpretation(user, interp) -> bool:
    return user.has_perm("geodata.view_all_interpretations") or interp.interpreter_id == user.pk


def can_change_interpretation(user, interp) -> tuple[bool, bool]:
    """Returns (allowed, reason_required). Reviewers may change anyone's label but must say why."""
    if user.has_perm("geodata.review_points"):
        return True, interp.interpreter_id != user.pk
    if interp.interpreter_id == user.pk and user.has_perm("geodata.change_interpretation"):
        if interp.point.is_resolved:
            return False, False
        return True, False
    return False, False


def coarsen(point, decimals: int = 3):
    """Round coordinates. Three decimals place a point within about 110 m."""
    return round(point.x, decimals), round(point.y, decimals)


def point_precision_for(user) -> int | None:
    """Exact coordinates for people who label or review; rounded for viewers."""
    return None if has_role(user, "interpreter") else 3


def metric(geom_field: str = "geom"):
    """Expression that reprojects to UTM 43N so areas and distances come out in metres."""
    return Transform(geom_field, settings.METRIC_SRID)


__all__ = [
    "points_visible_to",
    "points_in_zone",
    "can_label",
    "has_submitted",
    "can_see_map_class",
    "interpretations_visible_to",
    "can_view_interpretation",
    "can_change_interpretation",
    "coarsen",
    "point_precision_for",
    "metric",
    "role_of",
]
