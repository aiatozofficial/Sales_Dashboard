"""Deleting imported leads from the dashboard: gone for everybody, but never from the database."""
from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from activities.models import FollowUp, LeadActivity
from audit.models import AuditLog
from leads import importing
from leads.forms import LeadForm
from leads.models import Lead, LeadAssignment, LeadImportBatch
from leads.services import assign_leads
from reports import metrics
from reports.periods import Period

from .base import AppTestCase

MARKS = {"removed_at", "removed_by_id"}


class RemovedLeadTests(AppTestCase):
    def setUp(self):
        rows = "".join(f"Imported {n},97000000{n:02d},i{n}@x.test\n" for n in range(4))
        batch = importing.create_batch(SimpleUploadedFile("fair.csv", f"Name,Phone,Email\n{rows}".encode()), user=self.admin)
        importing.validate_batch(batch.pk, batch.column_mapping)
        self.batch = importing.confirm_batch(batch.pk, user=self.admin)
        self.leads = list(self.batch.leads.order_by("pk"))
        self.manual = self.make_leads(1)[0]
        self.lead = self.leads[0]
        assign_leads([self.lead.pk, self.manual.pk], self.ann, actor=self.admin)
        self.log(self.lead, self.ann, new_status="INTERESTED", next_follow_up_at=timezone.now() + timedelta(hours=1))
        self.client.force_login(self.owner)

    def records(self):
        """Every stored value of the leads and what belongs to them, apart from the marks."""
        return [
            [{k: v for k, v in row.items() if k not in MARKS} for row in model._base_manager.order_by("pk").values()]
            for model in (Lead, LeadAssignment, LeadActivity, FollowUp, LeadImportBatch)
        ]

    def remove(self, *leads, query="", **data):
        return self.client.post(reverse("panel:lead_remove") + query, {"leads": [lead.pk for lead in leads], **data}, follow=True)

    def text(self, name, *args, **query):
        response = self.client.get(reverse(name, args=args), query)
        return b"".join(response.streaming_content).decode() if response.streaming else response.content.decode()

    def test_records_stay_unchanged_and_come_back_complete(self):
        before = self.records()
        self.remove(*self.leads)
        self.assertEqual(self.records(), before)
        self.assertEqual((Lead.objects.count(), Lead.all_objects.count()), (1, 5))
        self.lead.refresh_from_db()
        self.assertEqual(self.lead.removed_by, self.owner)
        self.client.post(reverse("panel:import_removed"), {"leads": [lead.pk for lead in self.leads]})
        self.assertEqual(self.records(), before)
        self.assertEqual(Lead.objects.count(), 5)
        self.lead.refresh_from_db()
        self.assertEqual((self.lead.removed_at, self.lead.removed_by), (None, None))
        self.assertEqual(set(AuditLog.objects.filter(actor=self.owner).values_list("action", flat=True)), {"leads.removed", "leads.restored"})

    def test_only_the_super_admin(self):
        self.client.force_login(self.admin)
        for name, args in (("lead_remove", []), ("import_remove", [self.batch.pk]), ("import_removed", [])):
            self.assertEqual(self.client.post(reverse(f"panel:{name}", args=args), {"leads": [self.lead.pk]}).status_code, 403, name)
        self.assertEqual(Lead.objects.count(), 5)
        pages = [("panel:leads", []), ("panel:imports", []), ("panel:import_detail", [self.batch.pk])]
        for name, args in pages:
            self.assertNotIn("/remove", self.text(name, *args), name)
        self.client.force_login(self.owner)
        for name, args in pages:
            self.assertIn("/remove", self.text(name, *args), name)

    def test_gone_from_every_page_and_report(self):
        pages = [("panel:leads",), ("panel:activity",), ("panel:follow_ups",), ("panel:employee_detail", self.ann.pk),
                 ("panel:import_detail", self.batch.pk), ("panel:updates_list",)]
        reports = ("leads", "activity", "followups-all", "import-records")
        for page in pages:
            self.assertIn(self.lead.customer_name, self.text(*page), page)
        for key in reports:
            self.assertIn(self.lead.customer_name, self.text("panel:report_download", key, format="csv"), key)
        self.remove(self.lead)
        self.client.get(reverse("panel:leads"))  # shows the message
        for page in [*pages, ("panel:dashboard",)]:
            self.assertNotIn(self.lead.customer_name, self.text(*page), page)
        for key in reports:
            self.assertNotIn(self.lead.customer_name, self.text("panel:report_download", key, format="csv"), key)
        self.assertEqual(self.client.get(reverse("panel:lead_detail", args=[self.lead.pk])).status_code, 404)
        self.client.force_login(self.ann)
        for name in ("dashboard", "leads", "follow_ups", "activity"):
            self.assertNotIn(self.lead.customer_name, self.text(f"workspace:{name}"), name)
        self.assertEqual(self.client.get(reverse("workspace:lead_detail", args=[self.lead.pk])).status_code, 404)

    def test_figures_leave_them_out(self):
        self.remove(self.lead)
        for row in (metrics.team_metrics(Period()), metrics.one_employee_metrics(self.ann, Period())):
            self.assertEqual([row[k] for k in ("assigned", "total_leads", "calls", "contacted", "pending")], [1, 1, 0, 0, 0])
        self.assertEqual(self.client.get(reverse("panel:employees"), {"q": "ann"}).context["page"][0].open_leads, 1)
        form = self.client.get(reverse("panel:distribution")).context["form"]
        self.assertEqual(form.fields["employees"].queryset.get(pk=self.ann.pk).open_leads, 1)
        batch = self.client.get(reverse("panel:imports")).context["page"][0]
        self.assertEqual((batch.imported_count, batch.kept, batch.removed, batch.waiting), (4, 3, 1, 3))

    def test_no_more_work_on_them(self):
        self.remove(self.lead)
        with self.assertRaises(PermissionDenied):
            self.log(self.lead, self.ann)
        self.assertEqual(assign_leads([self.lead.pk], self.bob, actor=self.admin), 0)

    def test_leads_added_by_hand_are_kept(self):
        response = self.remove(self.lead, self.manual)
        self.assertContains(response, "1 lead deleted from the dashboard")
        self.assertContains(response, "1 lead not deleted")
        self.assertTrue(Lead.objects.filter(pk=self.manual.pk).exists())

    def test_all_matching_respects_the_filters(self):
        self.remove(query="?status=NEW&employee=none", all_matching="1")
        self.assertEqual(set(Lead.objects.all()), {self.lead, self.manual})
        self.remove(query="?created_from=nonsense", all_matching="1")
        self.assertEqual(Lead.objects.count(), 2)

    def test_a_whole_import_and_back(self):
        url = reverse("panel:import_remove", args=[self.batch.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        page = self.client.post(url, follow=True)
        self.assertContains(page, "The leads of this import were deleted from the dashboard")
        self.assertEqual(list(Lead.objects.all()), [self.manual])
        listed = reverse("panel:import_removed") + f"?batch={self.batch.pk}&q=Imported 1"
        self.assertContains(self.client.get(listed), "Imported 1")
        self.client.post(listed, {"all_matching": "1"})
        self.assertEqual(set(Lead.objects.all()), {self.manual, self.leads[1]})

    def test_still_a_duplicate(self):
        self.remove(self.lead)
        batch = importing.create_batch(SimpleUploadedFile("again.csv", f"Name,Phone\nAgain,{self.lead.phone}\n".encode()), user=self.admin)
        batch = importing.validate_batch(batch.pk, batch.column_mapping)
        self.assertEqual(batch.duplicate_count, 1)
        page = self.client.get(reverse("panel:import_detail", args=[batch.pk]), {"show": "DUPLICATE"})
        self.assertContains(page, "which was deleted from the dashboard")
        self.assertNotContains(page, reverse("panel:lead_detail", args=[self.lead.pk]))
        form = LeadForm({"customer_name": "Again", "phone": self.lead.phone, "email": self.lead.email, "priority": "LOW"})
        self.assertIn("A Super Admin can restore it", form.errors["phone"][0])
        self.assertIn("A Super Admin can restore it", form.errors["email"][0])
