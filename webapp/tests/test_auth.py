"""Authentication: password storage, MFA, sessions vs tokens."""
from unittest import mock

import pyotp
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse

from accounts.models import TOTPDevice, User
from accounts.tokens import issue_token

from .base import PASSWORD, TOTP_SECRET, ProjectTestCase


class PasswordStorageTests(ProjectTestCase):
    def test_passwords_are_salted_slow_hashes(self):
        a = User.objects.create_user("same1", password="identical-passphrase-xyz")
        b = User.objects.create_user("same2", password="identical-passphrase-xyz")
        algorithm, iterations, salt_a, _ = a.password.split("$")
        self.assertEqual(algorithm, "pbkdf2_sha256")
        self.assertGreaterEqual(int(iterations), 1_000_000)  # slow on purpose
        self.assertNotEqual(a.password, b.password)  # different salts, so identical passwords look different
        self.assertNotIn("identical-passphrase-xyz", a.password)

    def test_policy_prefers_length_and_blocks_common_passwords(self):
        for weak in ("lahore123", "password1234", "short"):
            with self.assertRaises(ValidationError):
                validate_password(weak)
        validate_password("correct horse battery staple lahore")  # long, no symbol rules needed


class SignupTests(ProjectTestCase):
    def test_new_accounts_get_no_role(self):
        resp = self.client.post(
            reverse("accounts:signup"),
            {"username": "newbie", "email": "n@example.org", "password1": PASSWORD, "password2": PASSWORD},
        )
        self.assertRedirects(resp, reverse("accounts:profile"))
        self.assertEqual(User.objects.get(username="newbie").role, "registered")
        self.assertEqual(self.client.get(reverse("portal:map")).status_code, 403)  # deny by default


class MfaTests(ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.user = self.users["viewer"]
        self.secret = pyotp.random_base32()
        TOTPDevice.objects.create(user=self.user, secret=self.secret, confirmed=True)

    def test_password_alone_is_not_enough(self):
        resp = self.client.post(reverse("accounts:login"), {"username": "viewer", "password": PASSWORD})
        self.assertRedirects(resp, reverse("accounts:otp"))
        self.assertEqual(self.client.get(reverse("portal:map")).status_code, 302)  # still signed out

    def test_wrong_then_right_code_and_no_replay(self):
        self.client.post(reverse("accounts:login"), {"username": "viewer", "password": PASSWORD})
        resp = self.client.post(reverse("accounts:otp"), {"code": "000000"})
        self.assertEqual(resp.status_code, 200)
        code = pyotp.TOTP(self.secret).now()
        resp = self.client.post(reverse("accounts:otp"), {"code": code})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.client.get(reverse("portal:map")).status_code, 200)
        # The same code cannot be used twice.
        self.client.logout()
        self.client.post(reverse("accounts:login"), {"username": "viewer", "password": PASSWORD})
        resp = self.client.post(reverse("accounts:otp"), {"code": code})
        self.assertEqual(resp.status_code, 200)

    def test_roles_that_need_mfa_are_sent_to_set_it_up(self):
        reviewer = self.users["reviewer"]
        reviewer.totp.delete()
        self.client.force_login(User.objects.get(pk=reviewer.pk))
        self.assertRedirects(self.client.get(reverse("portal:review_list")), reverse("accounts:mfa_setup") + "?required=1", fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse("api:patches")).status_code, 403)


class SessionAndTokenTests(ProjectTestCase):
    def test_logout_ends_access_immediately(self):
        client = self.as_user("viewer")
        self.assertEqual(client.get(reverse("api:patches")).status_code, 200)
        client.post(reverse("accounts:logout"))
        self.assertIn(client.get(reverse("api:patches")).status_code, (401, 403))

    def test_token_from_api_works_as_bearer(self):
        resp = self.client.post(reverse("api:token"), {"username": "viewer", "password": PASSWORD})
        self.assertEqual(resp.status_code, 200)
        token = resp.json()["token"]
        ok = self.client_class().get(reverse("api:patches"), HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(ok.status_code, 200)

    def test_token_requires_otp_when_mfa_is_on(self):
        resp = self.client.post(reverse("api:token"), {"username": "reviewer", "password": PASSWORD})
        self.assertEqual(resp.status_code, 401)
        code = pyotp.TOTP(TOTP_SECRET).now()
        resp = self.client.post(reverse("api:token"), {"username": "reviewer", "password": PASSWORD, "otp": code})
        self.assertEqual(resp.status_code, 200)

    def test_tampered_token_is_rejected(self):
        token = issue_token(self.users["viewer"])
        bad = token[:-2] + ("aa" if not token.endswith("aa") else "bb")
        self.assertEqual(self.client.get(reverse("api:patches"), HTTP_AUTHORIZATION=f"Bearer {bad}").status_code, 401)

    def test_token_expires(self):
        token = issue_token(self.users["viewer"])
        with override_settings(API_TOKEN_MAX_AGE_SECONDS=10), mock.patch("time.time", return_value=__import__("time").time() + 60):
            self.assertEqual(self.client.get(reverse("api:patches"), HTTP_AUTHORIZATION=f"Bearer {token}").status_code, 401)

    def test_token_survives_logout_but_not_revocation(self):
        viewer = User.objects.get(username="viewer")
        token = issue_token(viewer)
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        self.assertEqual(self.client.get(reverse("api:patches"), **headers).status_code, 200)
        client = self.as_user("viewer")
        client.post(reverse("accounts:token_revoke"))
        self.assertEqual(self.client_class().get(reverse("api:patches"), **headers).status_code, 401)

    def test_wrong_password_is_logged_without_the_password(self):
        from accounts.actor import acting_as
        from audit.models import AuditEvent

        self.client.post(reverse("accounts:login"), {"username": "viewer", "password": "not-the-password-at-all"})
        with acting_as("admin"):
            event = AuditEvent.objects.filter(action="auth.login_failed").latest("timestamp")
        self.assertEqual(event.after, {"username": "viewer"})
