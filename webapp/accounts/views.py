import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from audit.log import record

from . import mfa
from .forms import OtpForm, PasswordConfirmForm, SignupForm
from .roles import role_of
from .tokens import issue_token, revoke_tokens

PENDING_KEY = "pending_mfa_user_id"
PENDING_AT = "pending_mfa_started"
PENDING_NEXT = "pending_mfa_next"
PENDING_TTL = 300  # seconds allowed between password and second factor


def _safe_next(request, fallback):
    target = request.POST.get("next") or request.GET.get("next")
    if target and url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return target
    return fallback


def login_view(request):
    """Step 1: password. If the account has a second factor, continue to step 2 before signing in."""
    if request.user.is_authenticated:
        return redirect(settings.LOGIN_REDIRECT_URL)
    form = AuthenticationForm(request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.get_user()
        device = getattr(user, "totp", None) if hasattr(user, "totp") else None
        if device and device.confirmed:
            request.session[PENDING_KEY] = user.pk
            request.session[PENDING_AT] = int(time.time())
            request.session[PENDING_NEXT] = _safe_next(request, reverse(settings.LOGIN_REDIRECT_URL))
            return redirect("accounts:otp")
        login(request, user)
        return redirect(_safe_next(request, reverse(settings.LOGIN_REDIRECT_URL)))
    return render(request, "accounts/login.html", {"form": form, "next": request.GET.get("next", "")})


def otp_view(request):
    """Step 2: the code from the authenticator app."""
    user_id = request.session.get(PENDING_KEY)
    started = request.session.get(PENDING_AT, 0)
    if not user_id or time.time() - started > PENDING_TTL:
        request.session.pop(PENDING_KEY, None)
        messages.error(request, "Sign-in timed out. Enter your password again.")
        return redirect("accounts:login")
    user = get_user_model().objects.get(pk=user_id)
    form = OtpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if mfa.verify(user.totp, form.cleaned_data["code"]):
            next_url = request.session.get(PENDING_NEXT) or reverse(settings.LOGIN_REDIRECT_URL)
            for key in (PENDING_KEY, PENDING_AT, PENDING_NEXT):
                request.session.pop(key, None)
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            return redirect(next_url)
        record("auth.mfa_failed", request=request, actor=user)
        form.add_error("code", "That code is not valid. Check the time on your phone and try again.")
    return render(request, "accounts/otp.html", {"form": form})


@require_POST
def logout_view(request):
    logout(request)  # deletes the server-side session: access ends immediately
    return redirect(settings.LOGOUT_REDIRECT_URL)


def signup_view(request):
    """Self-registration creates an account with no role. An administrator assigns one."""
    form = SignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        record("account.signup", request=request, actor=user, target=user)
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        messages.info(request, "Account created. An administrator must assign you a role before you can see project data.")
        return redirect("accounts:profile")
    return render(request, "accounts/signup.html", {"form": form})


@login_required
def profile_view(request):
    device = getattr(request.user, "totp", None) if hasattr(request.user, "totp") else None
    new_token = request.session.pop("new_api_token", None)
    return render(
        request,
        "accounts/profile.html",
        {
            "role": role_of(request.user),
            "mfa_enabled": bool(device and device.confirmed),
            "mfa_required": role_of(request.user) in settings.MFA_REQUIRED_ROLES,
            "new_token": new_token,
            "token_hours": settings.API_TOKEN_MAX_AGE_SECONDS // 3600,
        },
    )


@login_required
def mfa_setup_view(request):
    device = mfa.get_or_create_device(request.user)
    if device.confirmed:
        messages.info(request, "Two-factor authentication is already on.")
        return redirect("accounts:profile")
    form = OtpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if mfa.verify(device, form.cleaned_data["code"]):
            device.confirmed = True
            device.save(update_fields=["confirmed"])
            record("auth.mfa_enabled", request=request, target=request.user)
            messages.success(request, "Two-factor authentication is on.")
            return redirect("accounts:profile")
        form.add_error("code", "That code did not match. Scan the QR code again and enter the current code.")
    uri = mfa.provisioning_uri(device)
    return render(
        request,
        "accounts/mfa_setup.html",
        {"form": form, "qr_svg": mfa.qr_svg(uri), "secret": device.secret, "required": request.GET.get("required")},
    )


@login_required
def mfa_disable_view(request):
    if role_of(request.user) in settings.MFA_REQUIRED_ROLES:
        messages.error(request, "Your role requires two-factor authentication, so it cannot be turned off.")
        return redirect("accounts:profile")
    form = PasswordConfirmForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if request.user.check_password(form.cleaned_data["password"]):
            if hasattr(request.user, "totp"):
                request.user.totp.delete()
            record("auth.mfa_disabled", request=request, target=request.user)
            messages.success(request, "Two-factor authentication is off.")
            return redirect("accounts:profile")
        form.add_error("password", "Wrong password.")
    return render(request, "accounts/confirm_password.html", {"form": form, "title": "Turn off two-factor authentication"})


@login_required
@require_POST
def token_issue_view(request):
    request.session["new_api_token"] = issue_token(request.user)
    record("auth.token_issued", request=request, target=request.user)
    return redirect("accounts:profile")


@login_required
@require_POST
def token_revoke_view(request):
    revoke_tokens(request.user)
    record("auth.tokens_revoked", request=request, target=request.user)
    messages.success(request, "All your API tokens are revoked.")
    return redirect("accounts:profile")
