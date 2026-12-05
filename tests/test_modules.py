"""The redesigned lead, distribution, activity, follow-up, analytics and report pages."""
from datetime import timedelta
from unittest import mock

from django.urls import reverse
from django.utils import timezone

from activities.filters import bucket_tabs
from activities.models import FollowUp
from leads.models import Lead, LeadImportBatch
from leads.services import assign_leads
from reports.catalog import CATEGORIES, REPORTS

from .base import AppTestCase


class ModuleTestCase(AppTestCase):
    def open(self, name, *args, user=None, **query):
        self.client.force_login(user or self.admin)
        response = self.client.get(reverse(name, args=args), query)
        self.assertEqual(response.status_code, 200)
        return response

    def make_batch(self, leads):
        batch = LeadImportBatch.objects.create(
            original_filename="fair.csv", uploaded_by=self.admin, status=LeadImportBatch.Status.COMPLETED,
            total_count=len(leads), imported_count=len(leads),
        )
        Lead.objects.filter(pk__in=[lead.pk for lead in leads]).update(import_batch=batch)
        return batch


class LeadPageTests(ModuleTestCase):
    def setUp(self):
        self.leads = self.make_leads(5)
        assign_leads([lead.pk for lead in self.leads[:3]], self.ann, actor=self.admin)
        assign_leads([self.leads[3].pk], self.bob, actor=self.admin)
        self.log(self.leads[0], self.ann, new_status="CONVERTED")
        self.batch = self.make_batch(self.leads[2:])

    def counts(self, response):
        return {tab["label"]: tab["count"] for tab in response.context["tabs"]}

    def test_quick_views_match_the_lists_they_open(self):
        response = self.open("panel:leads")
        self.assertEqual(self.counts(response), {"All": 5, "Unassigned": 1, "Open": 4, "New": 4, "Converted": 1})
        for tab in response.context["tabs"]:
            shown = self.open("panel:leads", status=tab["status"] or "", employee=tab["employee"] or "")
            self.assertEqual(shown.context["page"].paginator.count, tab["count"], tab["label"])
            self.assertEqual([t["label"] for t in shown.context["tabs"] if t["active"]], [tab["label"]])

    def test_quick_views_respect_the_other_filters(self):
        response = self.open("panel:leads", batch=self.batch.pk)
        self.assertEqual(response.context["page"].paginator.count, 3)
        self.assertEqual(self.counts(response), {"All": 3, "Unassigned": 1, "Open": 3, "New": 3, "Converted": 0})
        self.assertEqual(self.counts(self.open("panel:leads", q=self.leads[0].phone))["All"], 1)

    def test_employee_counts_and_actions_cover_only_their_own_leads(self):
        response = self.open("workspace:leads", user=self.ann, employee=self.bob.pk, batch=self.batch.pk)
        self.assertEqual(self.counts(response), {"All": 3, "Open": 2, "New": 2, "Converted": 1})
        self.assertNotIn("batch", response.context["form"].fields)
        page = self.open("workspace:lead_detail", self.leads[1].pk, user=self.ann).content.decode()
        self.assertNotIn(reverse("panel:lead_assign"), page)
        self.assertNotIn(reverse("panel:lead_edit", args=[self.leads[1].pk]), page)
        self.assertIn(reverse("panel:lead_assign"), self.open("panel:lead_detail", self.leads[1].pk).content.decode())


class DistributionPageTests(ModuleTestCase):
    def setUp(self):
        self.leads = self.make_leads(4)
        self.batch = self.make_batch(self.leads[:3])
        assign_leads([self.leads[0].pk], self.ann, actor=self.admin)

    def test_figures(self):
        figures = self.open("panel:distribution", batch=self.batch.pk).context["figures"]
        self.assertEqual(figures, {"imported": 3, "waiting": 3, "waiting_note": "2 from this import", "employees": 2, "held": 1})

    def test_manual_page_lists_only_unassigned_leads_whatever_is_asked(self):
        for query in ({}, {"employee": self.ann.pk}, {"status": "CONVERTED"}):
            rows = self.open("panel:distribution_manual", **query).context["page"].object_list
            self.assertEqual({lead.pk for lead in rows}, {lead.pk for lead in self.leads[1:]})
        rows = self.open("panel:distribution_manual", batch=self.batch.pk).context["page"].object_list
        self.assertEqual({lead.pk for lead in rows}, {lead.pk for lead in self.leads[1:3]})

    def test_manual_assignment_keeps_history_and_returns_to_the_page(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("panel:lead_assign") + f"?batch={self.batch.pk}", {
            "leads": [self.leads[1].pk], "employee": self.bob.pk, "note": "Speaks Tamil", "next": "distribution",
        })
        self.assertRedirects(response, reverse("panel:distribution_manual") + f"?batch={self.batch.pk}")
        self.leads[1].refresh_from_db()
        self.assertEqual(self.leads[1].assigned_to, self.bob)
        history = self.leads[1].assignments.get()
        self.assertEqual((history.employee, history.assigned_by, history.method, history.note), (self.bob, self.admin, "MANUAL", "Speaks Tamil"))

    def test_import_pages_show_what_is_still_waiting(self):
        self.assertEqual(self.open("panel:import_detail", self.batch.pk).context["waiting"], 2)
        self.assertEqual(self.open("panel:imports").context["page"].object_list[0].waiting, 2)


class ActivityAndFollowUpPageTests(ModuleTestCase):
    def test_pending_follow_ups_are_in_exactly_one_group(self):
        noon = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
        leads = self.make_leads(4)
        assign_leads([lead.pk for lead in leads], self.ann, actor=self.admin)
        for lead, hours in zip(leads, (-24, -2, 2, 24)):
            FollowUp.objects.create(lead=lead, employee=self.ann, due_at=noon + timedelta(hours=hours), created_by=self.ann)
        groups = {}
        with mock.patch("django.utils.timezone.now", return_value=noon):
            for key in ("overdue", "today", "upcoming", "pending", "completed"):
                tabs, rows = bucket_tabs(FollowUp.objects.all(), key)
                groups[key] = [row.lead_id for row in rows]
                self.assertEqual({tab["key"]: tab["count"] for tab in tabs}[key], len(groups[key]))
        ids = [lead.pk for lead in leads]
        self.assertEqual(groups, {"overdue": ids[:2], "today": ids[2:3], "upcoming": ids[3:], "pending": ids, "completed": []})

    def test_follow_ups_open_on_the_first_tab_with_something_to_do(self):
        later, late = self.make_leads(2)
        assign_leads([later.pk, late.pk], self.ann, actor=self.admin)
        def shown(**query):
            return self.open("workspace:follow_ups", user=self.ann, **query).context["show"]

        self.assertEqual(shown(), "today")
        FollowUp.objects.create(lead=later, employee=self.ann, due_at=timezone.now() + timedelta(days=3), created_by=self.ann)
        self.assertEqual(shown(), "upcoming")
        FollowUp.objects.create(lead=late, employee=self.ann, due_at=timezone.now() - timedelta(days=3), created_by=self.ann)
        self.assertEqual((shown(), shown(show="pending"), shown(show="nonsense")), ("overdue", "pending", "overdue"))
        self.assertEqual(self.open("panel:follow_ups", employee=self.bob.pk).context["show"], "today")

    def test_totals_follow_the_filters(self):
        lead, other = self.make_leads(2)
        assign_leads([lead.pk], self.ann, actor=self.admin)
        assign_leads([other.pk], self.bob, actor=self.admin)
        self.log(lead, self.ann)
        self.log(lead, self.ann, outcome="NO_ANSWER")
        self.log(other, self.bob, activity_type="EMAIL", outcome="REPLIED")
        self.assertContains(self.open("panel:activity"), "2 calls, 1 connected, 2 leads contacted")
        self.assertContains(self.open("panel:activity", employee=self.bob.pk), "0 calls, 0 connected, 1 lead")
        self.assertContains(self.open("workspace:activity", user=self.ann), "2 calls, 1 connected, 1 lead")

    def test_current_status_of_a_former_lead_is_hidden(self):
        lead = self.make_leads(1)[0]
        assign_leads([lead.pk], self.ann, actor=self.admin)
        self.log(lead, self.ann)
        assign_leads([lead.pk], self.bob, actor=self.admin)
        self.log(lead, self.bob, new_status="QUALIFIED")
        page = self.open("workspace:activity", user=self.ann)
        self.assertContains(page, "No longer assigned to you")
        self.assertNotContains(page, "Qualified")


class AnalyticsTests(ModuleTestCase):
    def setUp(self):
        one, two, three = self.make_leads(3)
        assign_leads([one.pk], self.ann, actor=self.admin)
        assign_leads([two.pk, three.pk], self.bob, actor=self.admin)
        self.log(one, self.ann)
        self.log(two, self.bob)
        self.log(three, self.bob)

    def test_sections_and_sorting(self):
        self.assertEqual(self.open("panel:performance", view="nonsense").context["section"], "team")
        self.assertEqual(self.open("panel:performance", view="trends").context["section"], "calls")  # an old address
        for sort, names in (("", ["Ann", "Bob"]), ("calls", ["Bob", "Ann"]), ("password", ["Ann", "Bob"])):
            response = self.open("panel:performance", view="employees", sort=sort)
            self.assertEqual([row["employee"].full_name for row in response.context["rows"]], names)

    def test_conversion_rate_says_what_it_is_based_on(self):
        self.assertContains(self.open("workspace:performance", user=self.bob, view="sales"), "0 of 2 assigned")


class ReportCentreTests(ModuleTestCase):
    def test_every_report_is_listed_once_under_its_category(self):
        groups = self.open("panel:reports").context["groups"]
        self.assertEqual([label for _, label, _ in groups], list(CATEGORIES.values()))
        self.assertCountEqual([r.key for _, _, reports in groups for r in reports], list(REPORTS))

    def test_type_and_outcome_apply_to_preview_and_file(self):
        lead = self.make_leads(1)[0]
        assign_leads([lead.pk], self.ann, actor=self.admin)
        self.log(lead, self.ann, remarks="By phone")
        self.log(lead, self.ann, remarks="By mail", activity_type="EMAIL", outcome="REPLIED")
        self.log(lead, self.ann, remarks="Missed", outcome="NO_ANSWER")
        for query, expected in (({"activity_type": "EMAIL"}, {"By mail"}), ({"outcome": "NO_ANSWER"}, {"Missed"}), ({}, {"By phone", "By mail", "Missed"})):
            page = self.open("panel:report", "activity", **query).content.decode()
            file = self.client.get(reverse("panel:report_download", args=["activity"]), {"format": "csv", **query})
            text = b"".join(file.streaming_content).decode()
            for content in (page, text):
                self.assertEqual({r for r in ("By phone", "By mail", "Missed") if r in content}, expected)


class EnhancementsTests(ModuleTestCase):
    def test_quick_search_respects_role_isolation(self):
        mine, other, pool = self.make_leads(3)
        mine.customer_name = "Zara Khan"
        other.customer_name = "Zara Patel"
        pool.customer_name = "Zara Unassigned"
        mine.save()
        other.save()
        pool.save()
        assign_leads([mine.pk], self.ann, actor=self.admin)
        assign_leads([other.pk], self.bob, actor=self.admin)

        self.client.force_login(self.ann)
        emp_resp = self.client.get(reverse("quick_search"), {"q": "Zara\x00"})
        self.assertEqual(emp_resp.status_code, 200)
        self.assertContains(emp_resp, "Zara Khan")
        self.assertNotContains(emp_resp, "Zara Patel")
        self.assertNotContains(emp_resp, "Zara Unassigned")

        self.client.force_login(self.admin)
        adm_resp = self.client.get(reverse("quick_search"), {"q": "Zara"})
        self.assertContains(adm_resp, "Zara Khan")
        self.assertContains(adm_resp, "Zara Patel")
        self.assertContains(adm_resp, "Zara Unassigned")

    def test_sorting_and_filter_chips(self):
        a, b = self.make_leads(2)
        a.customer_name, b.customer_name = "Aaron", "Zed"
        a.save()
        b.save()
        assign_leads([a.pk, b.pk], self.ann, actor=self.admin)

        asc = self.open("panel:leads", sort="name").context["page"].object_list
        desc = self.open("panel:leads", sort="-name").context["page"].object_list
        self.assertEqual([lead.customer_name for lead in asc], ["Aaron", "Zed"])
        self.assertEqual([lead.customer_name for lead in desc], ["Zed", "Aaron"])

        filtered = self.open("panel:leads", status="NEW", sort="invalid_field")
        self.assertContains(filtered, "Filtered by:")
        self.assertContains(filtered, "New")

    def test_quick_follow_up_completion_and_isolation(self):
        mine, other = self.make_leads(2)
        assign_leads([mine.pk], self.ann, actor=self.admin)
        assign_leads([other.pk], self.bob, actor=self.admin)
        f_mine = FollowUp.objects.create(lead=mine, employee=self.ann, due_at=timezone.now() - timedelta(hours=1), created_by=self.ann)
        f_other = FollowUp.objects.create(lead=other, employee=self.bob, due_at=timezone.now() - timedelta(hours=1), created_by=self.bob)

        self.client.force_login(self.ann)
        self.assertEqual(self.client.post(reverse("workspace:follow_up_complete"), {
            "follow_up": f_other.pk, "activity_type": "CALL", "outcome": "CONNECTED", "new_status": "INTERESTED", "remarks": "Nope",
        }).status_code, 404)

        resp = self.client.post(reverse("workspace:follow_up_complete"), {
            "follow_up": f_mine.pk, "activity_type": "CALL", "outcome": "CONNECTED", "new_status": "QUALIFIED",
            "remarks": "Confirmed budget", "next": reverse("workspace:follow_ups"),
        })
        self.assertRedirects(resp, reverse("workspace:follow_ups"))
        f_mine.refresh_from_db()
        mine.refresh_from_db()
        self.assertEqual(f_mine.status, FollowUp.Status.COMPLETED)
        self.assertEqual(mine.status, "QUALIFIED")

    def test_import_sample_template_download(self):
        import io
        from openpyxl import load_workbook

        self.client.force_login(self.admin)
        resp = self.client.get(reverse("panel:import_template"))
        self.assertEqual(resp.status_code, 200)
        wb = load_workbook(io.BytesIO(b"".join(resp.streaming_content)))
        rows = list(wb.active.iter_rows(values_only=True))
        self.assertEqual(rows[0][:3], ("Customer Name", "Phone Number", "Email"))
        self.assertEqual(len(rows), 3)

    def test_overview_period_and_audit_log_filters(self):
        self.client.force_login(self.owner)
        dash = self.client.get(reverse("panel:dashboard"), {"period": "7d"})
        self.assertEqual(dash.status_code, 200)
        self.assertEqual(dash.context["period_key"], "7d")
        audit = self.client.get(reverse("panel:audit_log"), {"category": "auth", "period": "30d"})
        self.assertEqual(audit.status_code, 200)
        self.assertContains(audit, "Sign-in &amp; security")
