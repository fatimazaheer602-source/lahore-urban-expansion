"""Role-based access control (RBAC).

Roles are Django groups. Each role adds permissions to the one below it, so the
role list is ordered from least to most privileged. A signed-in user with no group
is 'registered' and gets nothing beyond public pages: deny by default.
"""

ROLES = ["viewer", "interpreter", "reviewer", "admin"]

GROUP_NAMES = {
    "viewer": "Viewer",
    "interpreter": "Interpreter",
    "reviewer": "Reviewer",
    "admin": "Administrator",
}

_VIEWER = [
    "geodata.view_changepatch",
    "geodata.view_results",
    "geodata.run_process",
    "geodata.view_referencepoint",
]
_INTERPRETER = _VIEWER + [
    "geodata.label_points",
    "geodata.add_interpretation",
    "geodata.change_interpretation",
    "geodata.delete_interpretation",
    "geodata.view_interpretation",
]
_REVIEWER = _INTERPRETER + [
    "geodata.review_points",
    "geodata.view_all_interpretations",
    "geodata.add_referencepoint",
    "geodata.change_referencepoint",
    "geodata.delete_referencepoint",
]
_ADMIN = _REVIEWER + [
    "audit.view_auditevent",
    "accounts.view_user",
    "accounts.add_user",
    "accounts.change_user",
    "accounts.view_workzone",
    "accounts.add_workzone",
    "accounts.change_workzone",
    "accounts.delete_workzone",
    "auth.view_group",
]

ROLE_PERMISSIONS = {
    "viewer": _VIEWER,
    "interpreter": _INTERPRETER,
    "reviewer": _REVIEWER,
    "admin": _ADMIN,
}

RANK = {"anonymous": -2, "registered": -1, **{r: i for i, r in enumerate(ROLES)}}


def role_of(user) -> str:
    """Highest role the user holds. Cached on the user object for the request."""
    if user is None or not getattr(user, "is_authenticated", False) or not user.is_active:
        return "anonymous"
    cached = getattr(user, "_role_cache", None)
    if cached:
        return cached
    if user.is_superuser:
        role = "admin"
    else:
        names = set(user.groups.values_list("name", flat=True))
        role = next((r for r in reversed(ROLES) if GROUP_NAMES[r] in names), "registered")
    user._role_cache = role
    return role


def has_role(user, minimum: str) -> bool:
    return RANK[role_of(user)] >= RANK[minimum]


def assign_role(user, role: str) -> None:
    """Give the user exactly one role group (or none, for role='registered')."""
    from django.contrib.auth.models import Group

    user.groups.remove(*Group.objects.filter(name__in=GROUP_NAMES.values()))
    if role in GROUP_NAMES:
        user.groups.add(Group.objects.get(name=GROUP_NAMES[role]))
    user.is_staff = role == "admin" or user.is_superuser
    user.save(update_fields=["is_staff"])
    if hasattr(user, "_role_cache"):
        del user._role_cache
    if hasattr(user, "_perm_cache"):
        del user._perm_cache
    if hasattr(user, "_group_perm_cache"):
        del user._group_perm_cache
