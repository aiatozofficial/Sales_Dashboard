"""Fill an empty development database with realistic sample data."""
import random
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import EmployeeProfile, User
from activities.models import OUTCOMES_BY_TYPE, REACHED_OUTCOMES, ActivityType, FollowUp, LeadActivity, Outcome
from leads.models import CLOSED_STATUSES, Lead, LeadAssignment, LeadStatus, Priority

EMPLOYEES = ["Aarav Sharma", "Priya Nair", "Rohan Mehta", "Sneha Iyer", "Vikram Singh", "Ananya Das", "Karan Patel", "Meera Joshi"]
FIRST = ["Amit", "Neha", "Suresh", "Kavita", "Rahul", "Pooja", "Manish", "Divya", "Arjun", "Ritu", "Sanjay", "Isha", "Deepak", "Swati"]
LAST = ["Verma", "Gupta", "Reddy", "Kulkarni", "Bose", "Chopra", "Pillai", "Shah", "Menon", "Rao", "Jain", "Ghosh"]
COMPANIES = ["", "", "Sunrise Traders", "Bluepeak Interiors", "Orchid Foods", "Nova Textiles", "Greenfield Agro", "Metro Logistics"]
SOURCES = ["Website", "Trade fair", "Referral", "Facebook", "Google Ads", "Cold list"]
CITIES = ["Mumbai", "Pune", "Delhi", "Bengaluru", "Chennai", "Hyderabad", "Kolkata", "Ahmedabad"]
PRODUCTS = ["Annual plan", "Starter package", "Consultation", "Premium package"]
REMARKS = {
    True: ["Explained the offer, asked for a quotation.", "Interested, wants to discuss with a partner.", "Asked about pricing and delivery time.", "Requested details on WhatsApp."],
    False: ["Rang out, will try again.", "Line busy.", "Phone switched off."],
}


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument("--password", default="Demo-pass-2468", help="Password for every demo account")
        parser.add_argument("--leads", type=int, default=420)

    @transaction.atomic
    def handle(self, *args, password, leads, **options):
        if not settings.DEBUG:
            raise CommandError("Demo data can only be created when DEBUG is on.")
        if Lead.all_objects.exists() or User.objects.filter(email__endswith="@demo.example").exists():
            raise CommandError("The database already has leads or demo accounts.")
        rng = random.Random(7)
        now = timezone.now()
        admin = User.objects.create_superuser("owner@demo.example", password, full_name="Demo Owner")
        User.objects.create_user("admin@demo.example", password, full_name="Demo Admin", role=User.Role.ADMIN)
        team = []
        for number, name in enumerate(EMPLOYEES, start=1):
            user = User.objects.create_user(f"{name.split()[0].lower()}@demo.example", password, full_name=name, username=name.lower().replace(" ", "."))
            EmployeeProfile.objects.create(
                user=user, employee_id=f"EMP{number:03d}", phone=f"98200{number:05d}", department="Sales", designation="Sales Executive",
                joining_date=(now - timedelta(days=rng.randint(90, 900))).date(),
            )
            team.append(user)

        for index in range(leads):
            name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
            phone = f"9{700000000 + index * 7919}"
            created = now - timedelta(days=rng.uniform(0.2, 100))
            lead = Lead.objects.create(
                customer_name=name, phone=phone, phone_key=phone, email=f"{name.lower().replace(' ', '.')}{index}@mail.example",
                company_name=rng.choice(COMPANIES), source=rng.choice(SOURCES), city=rng.choice(CITIES), product=rng.choice(PRODUCTS),
                priority=rng.choices(Priority.values, [2, 5, 3])[0], created_by=admin,
            )
            owner = None if index % 14 == 0 else team[index % len(team)]
            if owner:
                assigned = created + timedelta(hours=2)
                LeadAssignment.objects.create(lead=lead, employee=owner, assigned_by=admin, method="AUTO", assigned_at=assigned)
                self._work(rng, lead, owner, assigned, now, skill=0.45 + 0.05 * (index % len(team)))
            Lead.objects.filter(pk=lead.pk).update(created_at=created, assigned_to=owner, status=lead.status)
        # One former employee, so the inactive state can be seen. Their leads are kept.
        team[-1].is_active = False
        team[-1].save()
        self.stdout.write(self.style.SUCCESS(f"Created {leads} leads and {len(team)} employees. All accounts use the password: {password}"))
        self.stdout.write("Super Admin owner@demo.example, Admin admin@demo.example, Employee aarav@demo.example")

    def _work(self, rng, lead, owner, at, now, skill):
        """Play through a plausible series of interactions and follow-ups."""
        path = [LeadStatus.CONNECTED, LeadStatus.INTERESTED, LeadStatus.QUALIFIED, LeadStatus.CONVERTED]
        pending = None
        for _ in range(rng.randint(0, 6)):
            at += timedelta(hours=rng.uniform(4, 130))
            if at >= now - timedelta(minutes=5):
                break
            kind = rng.choices(ActivityType.values, [8, 2, 1, 1, 0])[0]
            reached = rng.random() < skill
            outcomes = [o for o in OUTCOMES_BY_TYPE[kind] if (o in REACHED_OUTCOMES) == reached and o != Outcome.WRONG_NUMBER]
            previous, status = lead.status, lead.status
            if reached:
                status = path[path.index(status) + 1] if status in path[:-1] else LeadStatus.CONNECTED
                if rng.random() < 0.13:
                    status = rng.choice([LeadStatus.LOST, LeadStatus.NOT_INTERESTED])
            elif status == LeadStatus.NEW:
                status = LeadStatus.CALL_ATTEMPTED
            if pending:
                FollowUp.objects.filter(pk=pending.pk).update(status="COMPLETED", closed_at=at, closed_by=owner)
            due = None if status in CLOSED_STATUSES or rng.random() < 0.3 else at + timedelta(hours=rng.uniform(20, 150))
            lead.status = status
            remark = rng.choice(REMARKS[reached])
            LeadActivity.objects.create(
                lead=lead, performed_by=owner, lead_owner=owner, activity_type=kind, outcome=rng.choice(outcomes or OUTCOMES_BY_TYPE[kind]),
                interaction_at=at, recorded_at=at + timedelta(minutes=3), remarks=remark, next_follow_up_at=due,
                previous_status=previous if status != previous else "", new_status=status if status != previous else "",
                completed_follow_up=pending,
            )
            pending = FollowUp.objects.create(lead=lead, employee=owner, due_at=due, remarks=remark, created_by=owner, created_at=at) if due else None
            if status in CLOSED_STATUSES:
                break
            if due:
                at = due - timedelta(hours=rng.uniform(-9, 5))
        # Most old follow-ups were dealt with; leave a believable number overdue.
        if pending and pending.due_at < now - timedelta(days=4) and rng.random() < 0.93:
            FollowUp.objects.filter(pk=pending.pk).update(status="CANCELLED", closed_at=pending.due_at, closed_by=owner)
