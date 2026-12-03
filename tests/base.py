from datetime import timedelta
from itertools import count

from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import EmployeeProfile, User
from activities.services import log_activity
from leads.models import Lead

_numbers = count(1)


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"], SECURE_SSL_REDIRECT=False)
class AppTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_superuser("owner@x.test", "pw", full_name="Olive Owner")
        cls.admin = User.objects.create_user("admin@x.test", "pw", full_name="Adam Admin", role=User.Role.ADMIN)
        cls.ann = cls.make_employee("Ann")
        cls.bob = cls.make_employee("Bob")

    @staticmethod
    def make_employee(name):
        user = User.objects.create_user(f"{name.lower()}@x.test", "pw", full_name=name)
        EmployeeProfile.objects.create(user=user, employee_id=f"E-{name.upper()}")
        return user

    def make_leads(self, amount, **values):
        result = []
        for _ in range(amount):
            number = next(_numbers)
            phone = f"98{number:08d}"
            result.append(Lead(customer_name=f"Customer {number}", phone=phone, phone_key=phone, created_by=self.admin, **values))
        return Lead.objects.bulk_create(result)

    def log(self, lead, user, **values):
        data = {
            "activity_type": "CALL", "outcome": "CONNECTED", "remarks": "Talked",
            "interaction_at": timezone.now() - timedelta(minutes=1), **values,
        }
        return log_activity(lead.pk, user=user, **data)
