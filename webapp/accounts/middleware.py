from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

from .actor import clear_actor, set_actor
from .roles import role_of


class DatabaseActorMiddleware:
    """Sets app.user_id and app.role on the database session for every request.

    API requests authenticated by token are identified later, inside the DRF view,
    which calls set_actor again (geodata/api.py, ActorMixin).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        set_actor(getattr(request, "user", None))
        try:
            return self.get_response(request)
        finally:
            # Never leave one user's identity on a connection another request may reuse.
            clear_actor()


class MfaEnforcementMiddleware:
    """Roles listed in MFA_REQUIRED_ROLES must enrol a second factor before doing anything else."""

    ALLOWED_PREFIXES = ("/accounts/", "/static/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if (
            user is not None
            and user.is_authenticated
            and role_of(user) in settings.MFA_REQUIRED_ROLES
            and not request.path.startswith(self.ALLOWED_PREFIXES)
            and not _has_confirmed_totp(user)
        ):
            if request.path.startswith("/api/"):
                return JsonResponse({"detail": "Set up two-factor authentication first."}, status=403)
            return redirect(reverse("accounts:mfa_setup") + "?required=1")
        return self.get_response(request)


def _has_confirmed_totp(user) -> bool:
    device = getattr(user, "totp", None) if hasattr(user, "totp") else None
    return bool(device and device.confirmed)
