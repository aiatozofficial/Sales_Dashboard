"""Login, roles and isolation of employee data."""
from datetime import timedelta

from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.urls import URLPattern, reverse
from django.utils import timezone

from accounts.models import User
from audit.models import AuditLog
from leads.services import assign_leads
from panel.urls import urlpatterns as panel_urls
from reports.catalog import REPORTS
from workspace.urls import urlpatterns as workspace_urls

from .base import AppTestCase


def every_url(namespace, patterns):
    for pattern in patterns:
        assert isinstance(pattern, URLPattern)
        arguments = {"pk": 1, "key": "leads"}
        yield reverse(f"{namespace}:{pattern.name}", kwargs={k: arguments[k] for k in pattern.pattern.converters})


class RoleTests(AppTestCase):
    def test_everything_requires_login(self):
        for url in [*every_url("panel", panel_urls), *every_url("workspace", workspace_urls), "/", "/reminders/"]:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302, url)
            self.assertTrue(response["Location"].startswith("/login/"), url)

    def test_employee_cannot_open_any_admin_url(self):
        self.client.force_login(self.ann)
        for url in every_url("panel", panel_urls):
            self.assertEqual(self.client.get(url).status_code, 403, url)
            self.assertEqual(self.client.post(url).status_code, 403, url)

    def test_admin_cannot_open_employee_or_super_admin_pages(self):
        self.client.force_login(self.admin)
        for url in every_url("workspace", workspace_urls):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        for name in ("administrators", "administrator_create", "audit_log"):
            self.assertEqual(self.client.get(reverse(f"panel:{name}")).status_code, 403)

    def test_admin_cannot_take_over_another_administrator(self):
        self.client.force_login(self.admin)
        for name in ("account_reset", "account_status"):
            self.assertEqual(self.client.post(reverse(f"panel:{name}", args=[self.owner.pk])).status_code, 403)
        self.owner.refresh_from_db()
        self.assertTrue(self.owner.is_active and self.owner.check_password("pw"))

    def test_every_page_renders(self):
        lead = self.make_leads(1)[0]
        assign_leads([lead.pk], self.ann, actor=self.admin)
        self.log(lead, self.ann, next_follow_up_at=timezone.now() + timedelta(days=1))
        skip = {"import_detail", "import_mapping", "import_errors", "employee_release", "lead_assign", "account_status",
                "account_reset", "import_confirm", "import_cancel", "lead_export", "report_download"}
        self.client.force_login(self.owner)
        ids = {"employee": self.ann.pk, "administrator": self.admin.pk, "lead": lead.pk}
        for pattern in panel_urls:
            if pattern.name in skip:
                continue
            kwargs = {}
            if "pk" in pattern.pattern.converters:
                kwargs["pk"] = ids[pattern.name.split("_")[0]]
            if "key" in pattern.pattern.converters:
                kwargs["key"] = "leads"
            url = reverse(f"panel:{pattern.name}", kwargs=kwargs)
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.client.force_login(self.ann)
        for name in ("dashboard", "leads", "follow_ups", "activity", "performance", "downloads"):
            self.assertEqual(self.client.get(reverse(f"workspace:{name}")).status_code, 200, name)
        self.assertEqual(self.client.get(reverse("workspace:lead_detail", args=[lead.pk])).status_code, 200)


class IsolationTests(AppTestCase):
    def setUp(self):
        self.mine, self.other = self.make_leads(2)
        assign_leads([self.mine.pk], self.ann, actor=self.admin)
        assign_leads([self.other.pk], self.bob, actor=self.admin)
        self.client.force_login(self.ann)

    def post_activity(self, lead):
        return self.client.post(reverse("workspace:lead_detail", args=[lead.pk]), {
            "activity_type": "CALL", "outcome": "CONNECTED", "new_status": "INTERESTED", "remarks": "Hello",
            "interaction_at": timezone.localtime().strftime("%Y-%m-%dT%H:%M"),
        })

    def test_other_leads_are_invisible_and_read_only(self):
        url = reverse("workspace:lead_detail", args=[self.other.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.post_activity(self.other).status_code, 404)
        self.assertEqual(self.other.activities.count(), 0)
        page = self.client.get(reverse("workspace:leads"), {"employee": self.bob.pk, "q": ""})
        self.assertContains(page, self.mine.customer_name)
        self.assertNotContains(page, f">{self.other.customer_name}<")

    def test_own_lead_can_be_updated(self):
        self.assertEqual(self.post_activity(self.mine).status_code, 302)
        self.mine.refresh_from_db()
        self.assertEqual(self.mine.status, "INTERESTED")

    def test_access_ends_when_lead_is_reassigned(self):
        self.log(self.mine, self.ann, next_follow_up_at=timezone.now() + timedelta(hours=1))
        assign_leads([self.mine.pk], self.bob, actor=self.admin)
        self.assertEqual(self.client.get(reverse("workspace:lead_detail", args=[self.mine.pk])).status_code, 404)
        with self.assertRaises(PermissionDenied):
            self.log(self.mine, self.ann)
        self.assertNotContains(self.client.get(reverse("workspace:follow_ups")), self.mine.phone)

    def test_exports_contain_only_own_records(self):
        self.log(self.mine, self.ann, remarks="ANN-REMARK", next_follow_up_at=timezone.now() + timedelta(hours=1))
        self.log(self.other, self.bob, remarks="BOB-REMARK", next_follow_up_at=timezone.now() + timedelta(hours=1))
        for key in ("leads", "activity", "follow-ups", "performance"):
            # Extra parameters must not widen the scope.
            response = self.client.get(reverse("workspace:download", args=[key]), {"format": "csv", "employee": self.bob.pk})
            text = b"".join(response.streaming_content).decode()
            self.assertIn("Ann", text, key)
            for secret in ("Bob", "BOB-REMARK", self.other.phone):
                self.assertNotIn(secret, text, key)
        for key in REPORTS:
            if key not in ("leads", "activity", "performance"):
                self.assertEqual(self.client.get(reverse("workspace:download", args=[key]), {"format": "csv"}).status_code, 404)

    def test_own_history_hides_contact_details_of_former_leads(self):
        self.log(self.mine, self.ann)
        assign_leads([self.mine.pk], self.bob, actor=self.admin)
        response = self.client.get(reverse("workspace:download", args=["activity"]), {"format": "csv"})
        text = b"".join(response.streaming_content).decode()
        self.assertIn(self.mine.customer_name, text)
        self.assertNotIn(self.mine.phone, text)


class AccountTests(AppTestCase):
    def setUp(self):
        cache.clear()

    def login(self, username, password="pw"):
        return self.client.post(reverse("login"), {"username": username, "password": password})

    def test_login_by_email_or_employee_id(self):
        for username in ("ANN@x.test", "e-ann"):
            self.assertRedirects(self.login(username), "/", fetch_redirect_response=False)
            self.client.logout()

    def test_lockout_after_repeated_failures(self):
        for _ in range(5):
            self.assertEqual(self.login("ann@x.test", "wrong").status_code, 200)
        self.assertEqual(self.login("ann@x.test").status_code, 429)
        self.assertEqual(self.login("bob@x.test").status_code, 302)

    def test_deactivation_ends_the_session_and_keeps_history(self):
        lead = self.make_leads(1)[0]
        assign_leads([lead.pk], self.ann, actor=self.admin)
        self.log(lead, self.ann)
        self.login("ann@x.test")
        admin = self.client_class()
        admin.force_login(self.admin)
        admin.post(reverse("panel:account_status", args=[self.ann.pk]), {"active": "0"})
        self.assertEqual(self.client.get(reverse("workspace:dashboard")).status_code, 302)
        self.assertEqual(self.login("ann@x.test").status_code, 200)
        self.assertContains(admin.get(reverse("panel:employee_detail", args=[self.ann.pk])), lead.customer_name)

    def test_create_employee_then_forced_password_change(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("panel:employee_create"), {
            "employee_id": "emp900", "full_name": "Cara New", "email": "Cara@x.test", "role": "SUPER_ADMIN", "is_superuser": "1",
        })
        password = response.context["password"]
        user = User.objects.get(email="cara@x.test")
        self.assertEqual((user.role, user.is_superuser, user.profile.employee_id), ("EMPLOYEE", False, "EMP900"))
        self.client.logout()
        self.login("EMP900", password)
        self.assertRedirects(self.client.get(reverse("workspace:dashboard")), reverse("password_change"))
        new = "a-Better-one-77"
        self.client.post(reverse("password_change"), {"old_password": password, "new_password1": new, "new_password2": new})
        self.assertEqual(self.client.get(reverse("workspace:dashboard")).status_code, 200)
        self.assertNotIn(password, "".join(AuditLog.objects.values_list("description", flat=True)))

    def test_audit_entries_are_permanent(self):
        self.login("ann@x.test")
        entry = AuditLog.objects.get(action="auth.login")
        with self.assertRaises(TypeError):
            entry.save()
        with self.assertRaises(TypeError):
            entry.delete()

    def test_expired_session_during_htmx_request_reloads_the_page(self):
        response = self.client.get(reverse("workspace:leads"), headers={"HX-Request": "true", "HX-Target": "results"})
        self.assertIn("/login/", response["HX-Redirect"])
