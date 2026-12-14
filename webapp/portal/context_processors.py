from accounts.roles import role_of
from geodata.models import DataRelease


def site_state(request):
    release = DataRelease.objects.first()
    return {
        "current_release": release,
        "demo_data": bool(release and release.is_demo),
        "user_role": role_of(getattr(request, "user", None)),
    }
