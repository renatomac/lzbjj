from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse


class PaymentLoginTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="payer-login", email="payer-login@example.invalid", password="test-password")

    @override_settings(LOGIN_URL="/accounts/login/")
    def test_payment_redirect_uses_real_login_even_with_default_setting(self):
        response = self.client.get("/payments/attempts/ebb6d01f-a3d6-4a9f-b60b-1c85cb91c43d/")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith("/login?next="))

    def test_login_preserves_destination_and_rejects_external_redirect(self):
        for target, expected in [("/payments/", "/payments/"), ("https://evil.example/", reverse("dashboard")),
                                 ("//evil.example/", reverse("dashboard"))]:
            self.client.logout()
            response = self.client.post(reverse("login"), {"email": self.user.email, "password": "test-password", "next": target})
            self.assertEqual(response.url, expected)

    def test_form_retains_next_after_invalid_password(self):
        response = self.client.get(reverse("login"), {"next": "/payments/"})
        self.assertContains(response, 'name="next" value="/payments/"')
        response = self.client.post(reverse("login"), {"email": self.user.email, "password": "wrong", "next": "/payments/"})
        self.assertContains(response, 'name="next" value="/payments/"')
