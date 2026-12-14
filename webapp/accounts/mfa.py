"""Time-based one-time passwords (RFC 6238), compatible with Google Authenticator and similar apps."""
import io
import time

import pyotp
import qrcode
import qrcode.image.svg
from django.conf import settings

from .models import TOTPDevice


def get_or_create_device(user) -> TOTPDevice:
    device = getattr(user, "totp", None) if hasattr(user, "totp") else None
    if device is None:
        device = TOTPDevice.objects.create(user=user, secret=pyotp.random_base32())
    return device


def provisioning_uri(device: TOTPDevice) -> str:
    return pyotp.TOTP(device.secret).provisioning_uri(name=device.user.username, issuer_name=settings.MFA_ISSUER)


def qr_svg(uri: str) -> str:
    image = qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage, box_size=8)
    buffer = io.BytesIO()
    image.save(buffer)
    return buffer.getvalue().decode()


def verify(device: TOTPDevice, code: str) -> bool:
    """Accept the current 30-second code or one step either side, and never the same step twice."""
    code = (code or "").strip().replace(" ", "")
    if not code.isdigit() or len(code) != 6:
        return False
    totp = pyotp.TOTP(device.secret)
    now_step = int(time.time()) // 30
    for step in (now_step - 1, now_step, now_step + 1):
        if totp.at(step * 30) == code:
            if device.last_used_step is not None and step <= device.last_used_step:
                return False  # replay of a code that was already used
            device.last_used_step = step
            device.save(update_fields=["last_used_step"])
            return True
    return False
