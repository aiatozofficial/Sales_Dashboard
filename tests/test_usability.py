"""Accessible forms, helpful empty lists and consistent markup."""
import re
from pathlib import Path

from django.conf import settings
from django.urls import reverse

from leads.models import Lead

from .base import AppTestCase

TEMPLATES = Path(settings.BASE_DIR) / "templates"


class FormTests(AppTestCase):
    def test_errors_and_help_are_linked_to_their_fields(self):
        """Every id that aria-describedby points at exists, or screen readers would stay silent."""
        self.client.force_login(self.admin)
        pages = [
            self.client.post(reverse("panel:lead_create"), {"city": "Pune"}),
            self.client.post(reverse("panel:employee_create"), {"phone": "1"}),
            self.client.post(reverse("panel:import_upload"), {"default_source": "Fair"}),
            self.client.post(reverse("password_change"), {"old_password": "x"}),
        ]
        for response in pages:
            page = response.content.decode()
            referenced = " ".join(re.findall(r'aria-describedby="([^"]+)"', page)).split()
            self.assertTrue(any(name.endswith("_error") for name in referenced))
            for name in referenced:
                self.assertIn(f'id="{name}"', page)


class EmptyListTests(AppTestCase):
    def test_new_employee_is_told_what_happens_next(self):
        self.client.force_login(self.ann)
        self.assertContains(self.client.get(reverse("workspace:leads")), "as soon as an administrator assigns them")

    def test_empty_search_offers_to_clear_the_filters(self):
        self.make_leads(1)
        self.client.force_login(self.admin)
        for name in ("panel:leads", "panel:employees"):
            self.assertContains(self.client.get(reverse(name), {"q": "nobody"}), "btn-outline-secondary\" href=\"" + reverse(name) + "\">Clear filters")

    def test_lists_without_any_data_explain_the_first_step(self):
        self.assertFalse(Lead.objects.exists())
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("panel:leads")), "No leads yet")
        self.assertContains(self.client.get(reverse("panel:imports")), "No files imported yet")
        self.assertContains(self.client.get(reverse("panel:distribution_manual")), "Every open lead has an owner")


class TemplateTests(AppTestCase):
    def test_security_policy_and_icons(self):
        """No inline scripts or styles (the security policy blocks them), and icons are hidden from screen readers."""
        for path in TEMPLATES.rglob("*.html"):
            text = path.read_text("utf8")
            self.assertNotRegex(text, r'\sstyle="|\son(click|change|submit|load)="|<script>', path.name)
            for icon in re.findall(r'<i class="bi [^\n]*?></i>', text):
                self.assertIn("aria-hidden", icon, path.name)


class SearchTests(AppTestCase):
    def test_null_characters_are_ignored(self):
        """PostgreSQL refuses them, so they must not reach a query."""
        self.client.force_login(self.owner)
        for name in ("panel:employees", "panel:audit_log"):
            self.assertEqual(self.client.get(reverse(name), {"q": "\x00Ann"}).context["q"], "Ann")
        self.assertEqual(self.client.get(reverse("panel:leads"), {"q": "\x00"}).status_code, 200)
