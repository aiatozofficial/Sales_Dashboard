"""Importing, distribution and assignment."""
import io
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook, load_workbook

from activities.models import FollowUp
from leads import importing
from leads.models import Lead, LeadAssignment, LeadImportBatch
from leads.services import PlanChanged, assign_leads, distribute, plan_distribution, plan_signature, unassign_leads
from leads.validation import phone_key

from .base import AppTestCase


class PhoneTests(SimpleTestCase):
    def test_same_number_in_different_forms(self):
        for value in ("9876543210", "+91 98765-43210", "098765 43210", "0091 9876543210", "(98765) 43210"):
            self.assertEqual(phone_key(value), "9876543210", value)

    def test_rejected(self):
        for value in ("", "abc", "12345", "9.87654E+09", "0000000000", "98765 ext 43210x"):
            with self.assertRaises(ValidationError, msg=value):
                phone_key(value)


class DistributionTests(AppTestCase):
    def setUp(self):
        self.team = [self.ann, self.bob, *(self.make_employee(n) for n in ("Cid", "Dee", "Eve"))]

    def run_distribution(self, leads, team=None):
        team = team or self.team
        ids = [lead.pk for lead in leads]
        for user in team:
            user.profile.refresh_from_db()
        signature = plan_signature(plan_distribution(ids, team))
        for user in team:  # planning works on copies in real requests
            user.profile.refresh_from_db()
        return distribute(ids, [u.pk for u in team], expected_signature=signature, actor=self.admin)

    def test_103_leads_among_five(self):
        shares = self.run_distribution(self.make_leads(103))
        self.assertEqual(sorted((s.count for s in shares), reverse=True), [21, 21, 21, 20, 20])
        self.assertEqual(Lead.objects.unassigned().count(), 0)
        self.assertEqual(LeadAssignment.objects.filter(ended_at__isnull=True, method="AUTO").count(), 103)

    def test_existing_workload_is_balanced_and_closed_leads_ignored(self):
        assign_leads([lead.pk for lead in self.make_leads(6)], self.ann, actor=self.admin)
        assign_leads([lead.pk for lead in self.make_leads(9, status="LOST")], self.bob, actor=self.admin)
        shares = {s.employee: s.count for s in self.run_distribution(self.make_leads(4), [self.ann, self.bob])}
        self.assertEqual(shares, {self.ann: 0, self.bob: 4})

    def test_remainder_rotates(self):
        receivers = []
        for _ in range(5):
            lead = self.make_leads(1)
            receivers.append(next(s.employee.pk for s in self.run_distribution(lead) if s.count))
            Lead.objects.filter(pk=lead[0].pk).update(status="LOST")  # workloads are equal again
        self.assertEqual(len(set(receivers)), 5)

    def test_changed_situation_is_refused(self):
        ids = [lead.pk for lead in self.make_leads(4)]
        signature = plan_signature(plan_distribution(ids, self.team))
        assign_leads(ids[:1], self.ann, actor=self.admin)
        with self.assertRaises(PlanChanged):
            distribute(ids, [u.pk for u in self.team], expected_signature=signature, actor=self.admin)
        self.assertEqual(Lead.objects.unassigned().count(), 3)

    def test_preview_and_confirm_through_the_page(self):
        self.make_leads(7)
        self.client.force_login(self.admin)
        url, data = reverse("panel:distribution"), {"employees": [u.pk for u in self.team]}
        preview = self.client.post(url, data)
        self.assertEqual(Lead.objects.unassigned().count(), 7)
        self.client.post(url, {**data, "step": "confirm", "signature": preview.context["signature"]})
        self.assertEqual(Lead.objects.unassigned().count(), 0)


class AssignmentTests(AppTestCase):
    def test_reassignment_keeps_history_and_moves_follow_up(self):
        lead = self.make_leads(1)[0]
        assign_leads([lead.pk], self.ann, actor=self.admin)
        due = timezone.now() + timedelta(days=2)
        self.log(lead, self.ann, next_follow_up_at=due)
        self.assertEqual(assign_leads([lead.pk], self.bob, actor=self.admin, note="Ann is on leave"), 1)
        self.assertEqual(assign_leads([lead.pk], self.bob, actor=self.admin), 0)
        newest, oldest = lead.assignments.all()
        self.assertEqual((newest.employee, newest.previous_employee, newest.ended_at), (self.bob, self.ann, None))
        self.assertIsNotNone(oldest.ended_at)
        self.assertEqual(FollowUp.objects.get(status="TRANSFERRED").employee, self.ann)
        pending = FollowUp.objects.get(status="PENDING")
        self.assertEqual((pending.employee, pending.due_at), (self.bob, due))

    def test_unassign_and_inactive_employee(self):
        lead = self.make_leads(1)[0]
        assign_leads([lead.pk], self.ann, actor=self.admin)
        unassign_leads([lead.pk], actor=self.admin)
        lead.refresh_from_db()
        self.assertIsNone(lead.assigned_to)
        self.bob.is_active = False
        self.bob.save()
        for target in (self.bob, self.admin):
            with self.assertRaises(ValidationError):
                assign_leads([lead.pk], target, actor=self.admin)

    def test_bulk_assign_all_matching_follows_the_filter(self):
        web, fair = self.make_leads(30, source="Web"), self.make_leads(3, source="Fair")
        self.client.force_login(self.admin)
        url = reverse("panel:lead_assign")
        data = {"all_matching": "1", "action": "assign", "employee": self.ann.pk}
        self.client.post(f"{url}?source=Web", data)
        self.assertEqual(Lead.objects.filter(assigned_to=self.ann).count(), len(web))
        self.client.post(f"{url}?source=Nonsense", data)  # an invalid filter must not mean "everything"
        self.assertEqual(Lead.objects.unassigned().count(), len(fair))

    def test_edit_cannot_change_status_or_owner(self):
        lead = self.make_leads(1)[0]
        self.client.force_login(self.admin)
        self.client.post(reverse("panel:lead_edit", args=[lead.pk]), {
            "customer_name": "Renamed", "phone": "+91 99999 12345", "priority": "HIGH", "status": "CONVERTED", "assigned_to": self.ann.pk,
        })
        lead.refresh_from_db()
        self.assertEqual((lead.customer_name, lead.phone_key, lead.status, lead.assigned_to), ("Renamed", "9999912345", "NEW", None))


def xlsx(rows):
    book, output = Workbook(), io.BytesIO()
    for row in rows:
        book.active.append(row)
    book.save(output)
    return SimpleUploadedFile("leads.xlsx", output.getvalue())


ROWS = [
    ["Customer Name", "Mobile No.", "E-mail", "Priority", "City"],
    ["Good One", 9811111111, "one@x.test", "high", "Pune"],
    ["Good Two", 9822222222.0, "", "", ""],
    ["Same file", "+91 98111 11111", "", "", ""],
    ["", "9833333333", "", "", ""],
    [None, None, None, None, None],
    ["Bad phone", "n/a", "not-an-email", "whenever", ""],
    ["In database", "0" + "9844444444", "", "", ""],
]


class ImportTests(AppTestCase):
    def setUp(self):
        Lead.objects.create(customer_name="Old", phone="9844444444", phone_key="9844444444", created_by=self.admin)
        self.client.force_login(self.admin)

    def upload(self, file):
        return self.client.post(reverse("panel:import_upload"), {"file": file, "default_source": "Fair"})

    def test_full_flow(self):
        self.upload(xlsx(ROWS))
        batch = LeadImportBatch.objects.get()
        self.assertEqual(batch.column_mapping, {"customer_name": 0, "phone": 1, "email": 2, "priority": 3, "city": 4})
        mapping = self.client.get(reverse("panel:import_mapping", args=[batch.pk]))
        self.assertContains(mapping, "Good One")
        self.client.post(reverse("panel:import_mapping", args=[batch.pk]), {k: str(v) for k, v in batch.column_mapping.items()})
        self.assertEqual(Lead.objects.count(), 1)
        for show in ("VALID", "DUPLICATE", "INVALID"):
            self.assertEqual(self.client.get(reverse("panel:import_detail", args=[batch.pk]), {"show": show}).status_code, 200)
        self.client.post(reverse("panel:import_confirm", args=[batch.pk]))
        batch.refresh_from_db()
        self.assertEqual((batch.status, batch.total_count, batch.imported_count, batch.duplicate_count, batch.invalid_count),
                         ("COMPLETED", 6, 2, 2, 2))
        lead = Lead.objects.get(customer_name="Good One")
        self.assertEqual((lead.phone, lead.priority, lead.source, lead.import_batch), ("9811111111", "HIGH", "Fair", batch))
        self.assertEqual(Lead.objects.get(customer_name="Good Two").phone, "9822222222")

        self.client.post(reverse("panel:import_confirm", args=[batch.pk]))  # double click
        self.assertEqual(Lead.objects.count(), 3)

        response = self.client.get(reverse("panel:import_errors", args=[batch.pk]))
        sheet = load_workbook(io.BytesIO(b"".join(response.streaming_content))).active
        rows = list(sheet.iter_rows(values_only=True))
        self.assertEqual(rows[0][:4], ("Row", "Result", "Reason", "Customer Name"))
        self.assertEqual([row[0] for row in rows[1:]], [4, 5, 7, 8])  # row numbers as seen in Excel

    def test_duplicate_created_after_the_preview(self):
        batch = importing.create_batch(xlsx(ROWS[:2]), user=self.admin)
        importing.validate_batch(batch.pk, batch.column_mapping)
        Lead.objects.create(customer_name="Quick", phone="9811111111", phone_key="9811111111", created_by=self.admin)
        batch = importing.confirm_batch(batch.pk, user=self.admin)
        self.assertEqual((batch.imported_count, batch.duplicate_count), (0, 1))

    def test_csv_with_semicolons_and_old_encoding(self):
        file = SimpleUploadedFile("leads.csv", "Name;Phone\nJosé;9855555555\n".encode("cp1252"))
        headers, rows = importing.read_rows(file)
        self.assertEqual((headers, rows), (["Name", "Phone"], [(2, ["José", "9855555555"])]))

    def test_unusable_files_are_explained(self):
        files = [
            SimpleUploadedFile("a.xls", b"x"), SimpleUploadedFile("a.xlsx", b"not a workbook"),
            SimpleUploadedFile("a.csv", b"Name,Phone\n"), SimpleUploadedFile("a.exe", b"MZ"),
        ]
        for file in files:
            response = self.upload(file)
            self.assertTrue(response.context["form"].errors["file"], file.name)
        self.assertEqual(LeadImportBatch.objects.count(), 0)

    def test_lead_source_headers(self):
        for header in ("LEADSOURCE", "LeadSource", "Lead Source", "LEAD_SOURCE", "lead-source", "Source"):
            self.assertEqual(importing.guess_mapping(["CUSTOMERNAME", "PHONE", header]).get("source"), 2, header)
        self.assertEqual(importing.guess_mapping(["Name", "Phone", "Source", "LEADSOURCE"])["source"], 2)  # the plain name first
        self.assertNotIn("source", importing.guess_mapping(["Name", "Phone", "SOURCECODE", "DEALSIZE"]))

    def test_leadsource_reaches_the_lead(self):
        upload = SimpleUploadedFile("leads.csv", b"Name,Phone,LEADSOURCE\nAsha,9876500001,FB Ads\nRavi,9876500002,\n")
        batch = importing.create_batch(upload, user=self.admin)
        importing.validate_batch(batch.pk, batch.column_mapping)
        importing.confirm_batch(batch.pk, user=self.admin)
        self.assertEqual(dict(batch.leads.values_list("customer_name", "source")), {"Asha": "FB Ads", "Ravi": ""})

    def test_required_columns(self):
        batch = importing.create_batch(xlsx(ROWS), user=self.admin)
        response = self.client.post(reverse("panel:import_mapping", args=[batch.pk]), {"customer_name": "0", "email": "0"})
        self.assertEqual(set(response.context["form"].errors), {"phone", "email"})
