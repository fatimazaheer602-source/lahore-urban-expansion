"""Tell PostgreSQL who is making the current request.

Row-level security policies (geodata/migrations/0002_row_level_security.py) read
two session settings, app.user_id and app.role. Django connects to the database as
a single role, so without these settings the database could not tell users apart.
"""
from contextlib import contextmanager

from django.db import connection

from .roles import role_of


def set_actor(user=None, role: str | None = None) -> None:
    role = role or role_of(user)
    user_id = str(user.pk) if user is not None and getattr(user, "is_authenticated", False) else ""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT set_config('app.user_id', %s, false), set_config('app.role', %s, false)",
            [user_id, role],
        )


def clear_actor() -> None:
    if connection.connection is None:
        return
    with connection.cursor() as cursor:
        cursor.execute("SELECT set_config('app.user_id', '', false), set_config('app.role', '', false)")


@contextmanager
def acting_as(role: str = "system", user=None):
    """Run trusted code (management commands, data loading) with an explicit role."""
    set_actor(user=user, role=role)
    try:
        yield
    finally:
        clear_actor()
