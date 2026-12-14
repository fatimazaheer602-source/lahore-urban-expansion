from django.contrib.auth.models import AbstractUser
from django.contrib.gis.db import models


class WorkZone(models.Model):
    """An area a team member is responsible for.

    Spatial access rule: an interpreter may label a reference point only if the
    point lies inside her assigned zone. Reassigning the zone moves her rights with it.
    """

    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    geom = models.MultiPolygonField(srid=4326)  # GeoDjango adds a GiST index by default

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class User(AbstractUser):
    """Custom user so access attributes live on the account itself."""

    work_zone = models.ForeignKey(
        WorkZone,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="members",
        help_text="Interpreters may only label reference points inside this zone.",
    )
    token_version = models.PositiveIntegerField(
        default=0,
        help_text="Raising this number revokes every API token issued to the user.",
    )

    @property
    def role(self) -> str:
        from .roles import role_of

        return role_of(self)


class TOTPDevice(models.Model):
    """Second factor: 'something you have' (an authenticator app).

    Unlike a password, the TOTP secret must be stored in a recoverable form,
    because the server needs it to compute the expected code.
    """

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="totp")
    secret = models.CharField(max_length=64)
    confirmed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_step = models.BigIntegerField(null=True, blank=True)

    def __str__(self):
        return f"TOTP for {self.user}"
