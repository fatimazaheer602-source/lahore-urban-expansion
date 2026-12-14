"""Signed API tokens for scripts, QGIS and other programs.

A session keeps state on the server: deleting it signs the user out at once.
A token carries signed claims (who, which version, when issued), so the server only
checks the signature. The price is revocation: a token stays valid until it expires.
This app adds one cheap lookup, token_version, so a user or admin can revoke all
of a user's tokens immediately by raising that number.
"""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import AuthenticationFailed

SALT = "lulc.api-token.v1"


def issue_token(user) -> str:
    return signing.dumps({"uid": user.pk, "ver": user.token_version}, salt=SALT, compress=True)


def revoke_tokens(user) -> None:
    user.token_version += 1
    user.save(update_fields=["token_version"])


def read_token(token: str):
    """Return the user for a valid token, or raise AuthenticationFailed."""
    try:
        claims = signing.loads(token, salt=SALT, max_age=settings.API_TOKEN_MAX_AGE_SECONDS)
    except signing.SignatureExpired:
        raise AuthenticationFailed("Token expired.")
    except signing.BadSignature:
        raise AuthenticationFailed("Invalid token.")
    user = get_user_model().objects.filter(pk=claims.get("uid"), is_active=True).first()
    if user is None or user.token_version != claims.get("ver"):
        raise AuthenticationFailed("Token revoked.")
    return user


class SignedTokenAuthentication(BaseAuthentication):
    keyword = b"bearer"

    def authenticate(self, request):
        parts = get_authorization_header(request).split()
        if not parts or parts[0].lower() != self.keyword:
            return None
        if len(parts) != 2:
            raise AuthenticationFailed("Authorization header must be 'Bearer <token>'.")
        return (read_token(parts[1].decode()), None)

    def authenticate_header(self, request):
        return 'Bearer realm="api"'
