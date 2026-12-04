"""Protection that applies to the whole application: sign-in attempts, caching, CSRF, sessions, headers and changed addresses."""
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from activities.models import FollowUp
from audit.models import AuditLog
from leads.models import Lead, LeadImportBatch
from leads.services import assign_leads

from .base import AppTestCase


class SignInAttemptTests(AppTestCase):
    def login(self, name, password="wrong", address="10.0.0.1", client=None):
        return (client or self.client_class()).post(reverse("login"), {"username": name, "password": password}, REMOTE_ADDR=address).status_code

    def test_five_failures_whichever_name_is_used(self):
        for name in ("ann@x.test", "e-ann", "ANN@x.test", "E-ANN", " ann@x.test "):
            self.assertEqual(self.login(name), 200)
        self.assertEqual(self.login("e-ann", "pw"), 429)
        self.assertEqual(self.login("bob@x.test", "pw"), 302)  # other accounts, and the owner of this one elsewhere, are not affected
        self.assertEqual(self.login("ann@x.test", "pw", address="10.0.0.2"), 302)

    def test_it_ends_after_a_while_and_after_signing_in(self):
        for _ in range(4):
            self.login("ann@x.test")
        self.assertEqual(self.login("ann@x.test", "pw"), 302)
        for _ in range(5):
            self.assertEqual(self.login("ann@x.test"), 200)
        self.assertEqual(self.login("ann@x.test", "pw"), 429)
        AuditLog.objects.update(created_at=timezone.now() - timedelta(minutes=16))
        self.assertEqual(self.login("ann@x.test", "pw"), 302)

    def test_unknown_names_behave_the_same(self):
        answers = [self.login("nobody@x.test") for _ in range(6)]
        self.assertEqual(answers, [200] * 5 + [429])
        one, other = (self.client_class().post(reverse("login"), {"username": n, "password": "x"}).content.decode() for n in ("bob@x.test", "nobody2@x.test"))
        self.assertIn("match an active account", one)
        self.assertIn("match an active account", other)

    @override_settings(LOGIN_MAX_FAILURES_PER_ADDRESS=8)
    def test_one_address_can_not_try_many_accounts(self):
        for number in range(8):
            self.assertEqual(self.login(f"user{number}@x.test"), 200)
        self.assertEqual(self.login("bob@x.test", "pw"), 429)
        self.assertEqual(self.login("bob@x.test", "pw", address="10.0.0.2"), 302)

    def test_what_was_typed_is_not_stored(self):
        self.login("My-Secret-Password", "x")
        self.login("ann@x.test", "another-secret")
        log = "".join(f"{e.description}{e.metadata}" for e in AuditLog.objects.filter(action="auth.login_failed"))
        self.assertNotIn("ecret", log)
        self.assertIn("Failed sign-in for Ann", log)

    def test_odd_input(self):
        for name in ("", "\x00", "ann@x.test\x00", "a" * 5000, "' OR 1=1 --", "%"):
            self.assertEqual(self.login(name), 200, name[:20])


class PageTests(AppTestCase):
    def setUp(self):
        self.mine, self.other = self.make_leads(2)
        assign_leads([self.mine.pk], self.ann, actor=self.admin)
        assign_leads([self.other.pk], self.bob, actor=self.admin)

    def test_nothing_of_a_signed_in_person_is_cached(self):
        for user, names in ((self.ann, ("workspace:dashboard", "workspace:leads", "workspace:performance")), (self.admin, ("panel:dashboard", "panel:leads"))):
            self.client.force_login(user)
            for name in names:
                self.assertIn("no-store", self.client.get(reverse(name))["Cache-Control"], name)
        self.client.force_login(self.ann)
        self.assertIn("no-store", self.client.get(reverse("workspace:download", args=["leads"]), {"format": "csv"})["Cache-Control"])

    def test_headers(self):
        response = self.client.get(reverse("login"))
        policy = response["Content-Security-Policy"]
        self.assertIn("default-src 'self'", policy)
        self.assertNotIn("unsafe", policy)
        self.assertEqual((response["X-Frame-Options"], response["X-Content-Type-Options"], response["Referrer-Policy"]), ("DENY", "nosniff", "same-origin"))

    def test_forms_need_the_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post(reverse("login"), {"username": "ann@x.test", "password": "pw"}).status_code, 403)
        client.force_login(self.admin)
        for name, args in (("account_reset", [self.ann.pk]), ("account_status", [self.ann.pk]), ("employee_create", []), ("lead_assign", []), ("distribution", []), ("import_upload", [])):
            self.assertEqual(client.post(reverse(f"panel:{name}", args=args)).status_code, 403, name)

    def test_changes_need_post(self):
        self.client.force_login(self.owner)
        for name, args in (("account_reset", [self.ann.pk]), ("account_status", [self.ann.pk]), ("employee_release", [self.ann.pk]), ("lead_assign", [])):
            self.assertEqual(self.client.get(reverse(f"panel:{name}", args=args)).status_code, 405, name)
        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)

    def test_signing_in_starts_a_new_session_and_signing_out_ends_it(self):
        self.client.get(reverse("login"))
        self.client.post(reverse("login"), {"username": "ann@x.test", "password": "pw"})
        cookie = self.client.cookies["sessionid"]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")
        stolen = cookie.value
        self.client.post(reverse("logout"))
        thief = self.client_class()
        thief.cookies["sessionid"] = stolen
        self.assertEqual(thief.get(reverse("workspace:dashboard")).status_code, 302)

    def test_sign_in_never_sends_people_to_another_site(self):
        for target in ("https://evil.test/", "//evil.test", "javascript:alert(1)"):
            response = self.client_class().post(reverse("login"), {"username": "ann@x.test", "password": "pw", "next": target})
            self.assertNotIn("evil", response["Location"])
            self.assertTrue(response["Location"].startswith("/"))

    def test_changed_numbers_in_the_address_show_nothing_of_others(self):
        due = FollowUp.objects.create(lead=self.other, employee=self.bob, due_at=timezone.now(), created_by=self.bob)
        self.client.force_login(self.ann)
        url = reverse("workspace:lead_detail", args=[self.other.pk])
        for data in ({"action": "complete", "follow_up": due.pk, "closing_remarks": "x"}, {"form": "complete", "follow_up": due.pk}, {"action": "reschedule", "follow_up": due.pk, "due_at": "2030-01-01T10:00"}):
            self.assertEqual(self.client.post(url, data).status_code, 404)
        self.client.post(reverse("workspace:follow_ups"), {"follow_up": due.pk, "action": "complete", "closing_remarks": "x"})
        due.refresh_from_db()
        self.assertEqual((due.status, due.remarks), ("PENDING", ""))
        for name in ("leads", "follow_ups", "activity", "performance", "dashboard"):
            page = self.client.get(reverse(f"workspace:{name}"), {"employee": self.bob.pk, "lead": self.other.pk, "bucket": "all", "period": "all", "log": self.other.pk})
            for secret in (self.other.phone, f">{self.other.customer_name}<", "Bob"):
                self.assertNotIn(secret, page.content.decode(), name)
        self.assertFalse(Lead.objects.visible_to(self.ann).filter(pk=self.other.pk).exists())

    def test_customer_text_is_never_run_as_code(self):
        Lead.objects.filter(pk=self.mine.pk).update(customer_name="<script>alert(1)</script>", remarks="</script><img src=x onerror=alert(1)>")
        self.ann.full_name = "</script><script>alert(2)</script>"
        self.ann.save()
        self.client.force_login(self.admin)
        for name, query in (("panel:leads", {}), ("panel:dashboard", {}), ("panel:performance", {"view": "employees", "period": "all"}), ("panel:performance", {"view": "statuses"}), ("panel:employees", {})):
            page = self.client.get(reverse(name), query).content.decode()
            self.assertNotIn("<script>alert", page, name)
            self.assertNotIn("<img src=x", page, name)

    def test_only_spreadsheets_can_be_uploaded(self):
        self.client.force_login(self.admin)
        for name, content in (("x.exe", b"MZ"), ("x.xlsx", b"not a workbook"), ("x.html", b"<script>"), ("x.csv", b""), ("x.csv", b"\x00\x01\x02" * 50)):
            self.client.post(reverse("panel:import_upload"), {"file": SimpleUploadedFile(name, content)})
        self.assertEqual((LeadImportBatch.objects.count(), Lead.objects.count()), (0, 2))
