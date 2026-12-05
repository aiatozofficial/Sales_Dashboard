"""Creating and managing accounts: employee IDs, usernames, setup links, privileges and the audit trail."""
import io
import logging
from datetime import date, timedelta
from importlib import import_module
from unittest import mock

from django.apps import apps
from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.urls import reverse

from accounts import services
from accounts.models import EmployeeProfile, User
from audit.models import AuditLog

from .base import AppTestCase

NEW = "a-Better-one-77"


class AccountCase(AppTestCase):
    def setUp(self):
        cache.clear()
        self.client.force_login(self.admin)
        self.visitor = self.client_class()

    def create(self, client=None, **values):
        data = {"full_name": "Cara New", "email": "cara@x.test", "is_active": "1", **values}
        return (client or self.client).post(reverse("panel:employee_create"), data)

    def set_password(self, link, password=NEW, client=None):
        """Open the link like its owner would. Returns the last response."""
        client = client or self.visitor
        page = client.get(link, follow=True)
        if not page.context["validlink"]:
            return page
        return client.post(page.request["PATH_INFO"], {"new_password1": password, "new_password2": password})

    def login(self, username, password=NEW, client=None):
        response = (client or self.client_class()).post(reverse("login"), {"username": username, "password": password})
        return response.status_code == 302


class EmployeeFormTests(AccountCase):
    def test_everything_is_filled_in_by_default(self):
        response = self.create()
        user = User.objects.get(email="cara@x.test")
        self.assertEqual((user.staff_id, user.username, user.role, user.state), ("EMP001", "cara.new", "EMPLOYEE", "invited"))
        self.assertContains(response, "EMP001")
        self.create(email="second@x.test")
        second = User.objects.get(email="second@x.test")
        self.assertEqual((second.staff_id, second.username), ("EMP002", "cara.new2"))

    def test_all_details_and_a_custom_id(self):
        self.create(employee_id="ny-07", username="Cara.N", phone="98765", department="Sales", designation="Lead", joining_date="2026-02-03", is_active="0")
        user = User.objects.get(email="cara@x.test")
        profile = user.profile
        self.assertEqual((profile.employee_id, user.username, profile.phone, profile.department, profile.designation, profile.joining_date, user.is_active),
                         ("NY-07", "cara.n", "98765", "Sales", "Lead", date(2026, 2, 3), False))
        self.assertEqual(services.next_employee_id(), "EMP001")  # other numbering does not disturb the automatic one
        page = self.client.get(reverse("panel:employees"), {"q": "sales"})
        self.assertEqual([p.email for p in page.context["page"]], ["cara@x.test"])
        self.assertContains(self.client.get(reverse("panel:employee_create")), '<option value="Sales">')

    def test_ids_usernames_and_emails_belong_to_one_person(self):
        self.create(employee_id="EMP005", username="cara")
        for field, value in (("employee_id", "emp005"), ("employee_id", "CARA"), ("username", "Emp005"), ("username", "CARA"), ("email", "CARA@x.test")):
            response = self.create(**{"email": "other@x.test", field: value})
            self.assertIn(field, response.context["form"].errors, (field, value))
        for field, value in (("username", "ann@x.test"), ("username", "a"), ("employee_id", "<b>"), ("employee_id", "E" * 21)):
            self.assertIn(field, self.create(**{"email": "other@x.test", field: value}).context["form"].errors, (field, value))
        self.assertFalse(User.objects.filter(email="other@x.test").exists())

    def test_the_database_refuses_duplicates_too(self):
        for change in (lambda: EmployeeProfile.objects.filter(user=self.bob).update(employee_id="e-ann"),
                       lambda: User.objects.filter(pk=self.bob.pk).update(username="SAME")):
            User.objects.filter(pk=self.ann.pk).update(username="same")
            with self.assertRaises(IntegrityError), transaction.atomic():
                change()

    def test_two_administrators_at_the_same_moment(self):
        EmployeeProfile.objects.filter(user=self.ann).update(employee_id="EMP001")
        real = services.next_employee_id
        with mock.patch("accounts.services.next_employee_id", side_effect=["EMP001", "EMP001", real()]):  # others were faster, twice
            self.create()
        self.assertEqual(User.objects.get(email="cara@x.test").staff_id, "EMP002")
        self.assertEqual(AuditLog.objects.filter(action="account.created").count(), 1)

    def test_editing_keeps_old_and_new_values_in_the_audit_log(self):
        url = reverse("panel:employee_edit", args=[self.ann.pk])
        User.objects.filter(pk=self.ann.pk).update(username="ann")
        data = {"employee_id": "E-ANN", "username": "ann", "full_name": "Ann Lee", "email": "ann@x.test", "department": "Service", "is_active": "0"}
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.ann.refresh_from_db()
        self.assertEqual((self.ann.full_name, self.ann.profile.department, self.ann.is_active), ("Ann Lee", "Service", False))
        self.assertEqual(AuditLog.objects.get(action="account.updated").metadata["changes"], {"Full name": ["Ann", "Ann Lee"], "Department": ["", "Service"]})
        self.assertEqual(AuditLog.objects.filter(action="account.deactivated", actor=self.admin, object_id=str(self.ann.pk)).count(), 1)
        self.client.post(url, data)
        self.assertEqual(AuditLog.objects.filter(action__startswith="account.").count(), 2)  # nothing changed, nothing logged

    def test_the_employee_id_is_shown_and_reported(self):
        for name in ("panel:employees", "panel:performance"):
            self.assertContains(self.client.get(reverse(name), {"view": "employees"}), "E-ANN")
        self.assertContains(self.client.get(reverse("panel:employee_detail", args=[self.ann.pk])), "E-ANN")
        for key in ("employees", "leads-assigned", "activity", "followups-all", "performance"):
            self.assertIn("Employee ID", self.client.get(reverse("panel:report_download", args=[key]), {"format": "csv", "period": "all"}).getvalue().decode("utf-8-sig").splitlines()[0], key)


class TemporaryPasswordTests(AccountCase):
    """An administrator can set the first password. Its owner has to replace it, so nobody else knows the one in use."""

    def set(self, **values):
        return self.create(**{"password_method": "temporary", "password1": NEW, "password2": NEW, **values})

    def test_from_creation_to_the_first_sign_in(self):
        response = self.set()
        self.assertContains(response, f"Temporary password: {NEW}")
        self.assertIn("no-store", response["Cache-Control"])
        user = User.objects.get(email="cara@x.test")
        self.assertTrue(user.check_password(NEW) and user.must_change_password)
        self.assertNotIn(NEW, "".join(f"{e.description}{e.metadata}" for e in AuditLog.objects.all()) + user.password)
        self.assertContains(self.client.get(reverse("panel:employees")), "Temporary password")
        employee = self.client_class()
        self.assertTrue(self.login("emp001", NEW, employee))
        self.assertRedirects(employee.get(reverse("workspace:leads")), reverse("password_change"))
        employee.post(reverse("password_change"), {"old_password": NEW, "new_password1": "My-own-one-88", "new_password2": "My-own-one-88"})
        self.assertEqual(employee.get(reverse("workspace:leads")).status_code, 200)
        self.assertFalse(self.login("emp001", NEW))
        self.assertNotContains(self.client.get(reverse("panel:employees")), "Temporary password")

    def test_weak_and_different_passwords_are_refused(self):
        for values, field in (({"password1": "", "password2": ""}, "password1"), ({"password2": "x"}, "password2"), ({"password1": "short", "password2": "short"}, "password1"),
                              ({"password1": "1234567890", "password2": "1234567890"}, "password1"), ({"password1": "cara@x.test", "password2": "cara@x.test"}, "password1")):
            self.assertIn(field, self.set(**values).context["form"].errors, values)
        self.assertFalse(User.objects.filter(email="cara@x.test").exists())

    def test_the_link_is_still_possible_and_ignores_a_typed_password(self):
        response = self.set(password_method="link")
        self.assertFalse(User.objects.get(email="cara@x.test").has_usable_password())
        self.assertRedirects(self.set_password(response.context["link"]), reverse("login"))

    def test_reset_with_a_temporary_password(self):
        employee = self.client_class()
        self.login("ann@x.test", "pw", employee)
        url = reverse("panel:account_reset", args=[self.ann.pk])
        self.assertContains(self.client.get(reverse("panel:account_password", args=[self.ann.pk])), url)
        self.client.post(url, {"password_method": "temporary", "password1": "short", "password2": "short"})
        self.assertTrue(self.login("ann@x.test", "pw"))  # nothing changed yet
        self.assertContains(self.client.post(url, {"password_method": "temporary", "password1": NEW, "password2": NEW}), NEW)
        self.assertEqual(employee.get(reverse("workspace:leads")).status_code, 302)
        self.assertFalse(self.login("ann@x.test", "pw"))
        self.assertTrue(self.login("ann@x.test", NEW))
        self.assertEqual(AuditLog.objects.get(action="account.password_reset").description, "Set a temporary password for Ann")

    def test_only_for_accounts_one_may_manage(self):
        for target in (self.owner, self.admin):
            self.assertEqual(self.client.get(reverse("panel:account_password", args=[target.pk])).status_code, 403)
            self.assertEqual(self.client.post(reverse("panel:account_reset", args=[target.pk]), {"password_method": "temporary", "password1": NEW, "password2": NEW}).status_code, 403)
        self.client.force_login(self.ann)
        self.assertEqual(self.client.get(reverse("panel:account_password", args=[self.bob.pk])).status_code, 403)


class SetupLinkTests(AccountCase):
    def test_from_invitation_to_first_sign_in(self):
        link = self.create().context["link"]
        user = User.objects.get(email="cara@x.test")
        self.assertFalse(user.has_usable_password())
        for password in ("", "!", user.password):
            self.assertFalse(self.login("cara@x.test", password))
        self.assertContains(self.set_password(link, "cara.new"), "too short")
        self.assertRedirects(self.set_password(link), reverse("login"))
        user.refresh_from_db()
        self.assertEqual(user.state, "active")
        for name in ("cara@x.test", "Cara.New", "emp001"):
            self.assertTrue(self.login(name), name)
        self.assertEqual(AuditLog.objects.get(action="account.password_set").actor, user)

    def test_a_link_works_once(self):
        link = self.create().context["link"]
        self.set_password(link)
        self.assertContains(self.set_password(link, "another-Good-1", self.client_class()), "no longer works")
        self.assertTrue(self.login("cara@x.test"))

    def test_a_link_expires_and_can_not_be_changed_to_another_account(self):
        link = self.create().context["link"]
        with override_settings(PASSWORD_RESET_TIMEOUT=-1):
            self.assertContains(self.visitor.get(link), "no longer works")
        head, _, token = link.rstrip("/").rpartition("/")
        other = services.setup_link(self.owner, mock.Mock(build_absolute_uri=lambda path: path)).rstrip("/").rpartition("/")[0]
        self.assertContains(self.visitor.get(f"{other}/{token}/"), "no longer works")
        self.assertContains(self.visitor.get(f"{head}/{token[:-1]}{'0' if token[-1] != '0' else '1'}/"), "no longer works")

    def test_a_reset_ends_the_password_the_sessions_and_older_links(self):
        employee = self.client_class()
        self.assertTrue(self.login("ann@x.test", "pw", employee))
        first = self.client.post(reverse("panel:account_reset", args=[self.ann.pk])).context["link"]
        self.assertEqual(employee.get(reverse("workspace:dashboard")).status_code, 302)
        self.assertFalse(self.login("ann@x.test", "pw"))
        second = self.client.post(reverse("panel:account_reset", args=[self.ann.pk])).context["link"]
        self.assertContains(self.visitor.get(first), "no longer works")
        self.assertRedirects(self.set_password(second), reverse("login"))
        self.assertTrue(self.login("e-ann"))
        self.assertEqual(AuditLog.objects.filter(action="account.password_reset", actor=self.admin).count(), 2)

    def test_not_for_inactive_accounts(self):
        link = self.create(is_active="0").context["link"]
        self.assertContains(self.visitor.get(link), "no longer works")
        user = User.objects.get(email="cara@x.test")
        self.client.post(reverse("panel:account_status", args=[user.pk]), {"active": "1"})
        self.assertRedirects(self.set_password(link), reverse("login"))

    def test_links_and_passwords_are_not_stored(self):
        link = self.create().context["link"]
        self.set_password(link)
        log = "".join(f"{e.description}{e.metadata}" for e in AuditLog.objects.all())
        self.assertNotIn(link.rstrip("/").rpartition("/")[2], log)
        self.assertNotIn(NEW, log)
        self.assertTrue(User.objects.get(email="cara@x.test").password.split("$")[0])
        self.assertNotIn(NEW, User.objects.get(email="cara@x.test").password)
        self.assertIn("no-store", self.client.post(reverse("panel:account_reset", args=[self.bob.pk]))["Cache-Control"])

    def test_passwords_are_hashed_with_djangos_default(self):
        from django.conf import global_settings
        self.assertEqual(global_settings.PASSWORD_HASHERS[0], "django.contrib.auth.hashers.PBKDF2PasswordHasher")
        self.assertFalse(hasattr(import_module("config.settings"), "PASSWORD_HASHERS"))


class PasswordManagementTests(AccountCase):
    """What an administrator sees and does: set up, share, check, reset."""

    def page(self, name="employee_detail", user=None, client=None):
        return (client or self.client).get(reverse(f"panel:{name}", args=[user.pk] if user else []))

    def reset(self, user, client=None, **data):
        return (client or self.client).post(reverse("panel:account_reset", args=[user.pk]), {"password_method": "link", **data})

    def test_set_up_share_and_complete(self):
        for manager in (self.admin, self.owner):
            self.client.force_login(manager)
            user = User.objects.create_user(f"new{manager.pk}@x.test", None, full_name="Newt Person")
            EmployeeProfile.objects.create(user=user, employee_id=f"N{manager.pk}")
            url = reverse("panel:account_password", args=[user.pk])
            for page in (self.page(user=user), self.page("employees"), self.page("productivity_person", user)):
                self.assertContains(page, url)
                self.assertContains(page, "Set up password")
            self.assertContains(self.page(user=user), "No setup link has been made")
            self.assertEqual(self.client.get(url).context["form"]["password_method"].value(), "link")
            made = self.reset(user)
            self.assertContains(made, made.context["link"])
            self.assertContains(made, "Nothing has been emailed")
            self.assertContains(self.page(user=user), "has not been used")
            self.assertRedirects(self.set_password(made.context["link"], client=self.client_class()), reverse("login"))
            page = self.page(user=user)
            self.assertContains(page, "chose their own password on")
            self.assertContains(page, "Reset password")
            self.assertNotContains(page, "Password not set")
            self.assertTrue(self.login(user.email))

    def test_the_status_knows_when_a_link_has_stopped_working(self):
        self.reset(self.ann)
        details = services.password_details(User.objects.get(pk=self.ann.pk))
        self.assertTrue(details["link_works"])
        self.assertEqual(details["expires"] - details["at"], timedelta(days=3))
        with override_settings(PASSWORD_RESET_TIMEOUT=-1):
            self.assertContains(self.page(user=self.ann), "no longer works")
        link = self.reset(self.ann).context["link"]
        self.client.post(reverse("panel:employee_edit", args=[self.ann.pk]), {"full_name": "Ann", "email": "other@x.test", "employee_id": self.ann.profile.employee_id, "username": "ann", "is_active": "1"})
        self.assertContains(self.page(user=self.ann), "no longer works")
        self.assertContains(self.visitor.get(link), "no longer works")

    def test_three_days_and_not_longer(self):
        link = self.reset(self.ann).context["link"]
        now = default_token_generator._now()
        for days, works in ((timedelta(days=3, seconds=-5), True), (timedelta(days=3, seconds=5), False)):
            with mock.patch.object(type(default_token_generator), "_now", return_value=now + days):
                self.assertEqual(self.client_class().get(link, follow=True).context["validlink"], works)

    def test_the_status_is_only_for_managers_of_the_account(self):
        url = reverse("panel:account_password_status", args=[self.ann.pk])
        self.assertContains(self.client.get(url), "Password set")
        self.assertEqual(self.page("account_password_status", self.owner).status_code, 403)
        for person, code in ((self.ann, 403), (self.bob, 403), (self.owner, 200)):
            self.client.force_login(person)
            self.assertEqual(self.client.get(url).status_code, code)
        self.assertEqual(self.page("account_password_status", self.admin).status_code, 200)
        self.assertEqual(self.reset(self.owner).status_code, 403)  # one's own password is changed with the old one
        self.client.force_login(self.ann)
        for target in (self.ann, self.bob, self.admin):
            self.assertEqual(self.reset(target).status_code, 403)
            self.assertEqual(self.page("account_password", target).status_code, 403)

    def test_a_super_admin_sets_up_administrators(self):
        self.client.force_login(self.owner)
        self.assertContains(self.page("administrators"), reverse("panel:account_password", args=[self.admin.pk]))
        self.assertNotContains(self.page("administrators"), reverse("panel:account_password", args=[self.owner.pk]))
        self.assertRedirects(self.set_password(self.reset(self.admin).context["link"]), reverse("login"))
        self.assertTrue(self.login(self.admin.email))

    def test_inactive_accounts_can_be_prepared(self):
        User.objects.filter(pk=self.ann.pk).update(is_active=False)
        self.assertContains(self.page(user=self.ann), reverse("panel:account_password", args=[self.ann.pk]))
        made = self.reset(self.ann)
        self.assertContains(made, "Activate it first")
        self.assertContains(self.visitor.get(made.context["link"]), "no longer works")

    def test_a_new_password_ends_the_pause_after_failed_sign_ins(self):
        for _ in range(settings.LOGIN_MAX_FAILURES):
            self.login("ann@x.test", "wrong")
        self.assertFalse(self.login("ann@x.test", "pw"))
        self.set_password(self.reset(self.ann).context["link"])
        self.assertTrue(self.login("ann@x.test"))
        for _ in range(settings.LOGIN_MAX_FAILURES):
            self.login("bob@x.test", "wrong")
        self.assertFalse(self.login("bob@x.test", "pw"))  # only for that person

    def test_trying_the_link_as_the_administrator(self):
        """In the administrator's own browser it must be clear whose password it is, and who is signed in."""
        link = self.reset(self.ann).context["link"]
        self.assertContains(self.client.get(link, follow=True), "You are signed in as")
        self.set_password(link, client=self.client)
        self.assertContains(self.client.get(reverse("panel:dashboard")), "You are still signed in as")

    def test_the_logs_do_not_contain_the_link(self):
        path = self.reset(self.ann).context["link"].replace("http://testserver", "")
        token = path.rstrip("/").rpartition("/")[2]
        root, server = logging.getLogger("django"), logging.getLogger("django.server")
        texts = []
        for logger in (root, server):
            handler = logger.handlers[0]
            stream = io.StringIO()
            with mock.patch.object(handler, "stream", stream):
                logger.warning('"%s" %s %s', f"GET {path} HTTP/1.1", "404", 12)
                logger.warning("Not Found: %s", path)
            texts.append(stream.getvalue())
        self.assertEqual("".join(texts).count("[hidden]"), 4)
        self.assertNotIn(token, "".join(texts))
        self.assertIn("/welcome/", texts[0])


class PrivilegeTests(AccountCase):
    def test_an_admin_manages_employees_only(self):
        second = User.objects.create_user("second@x.test", "pw", full_name="Sam Second", role="ADMIN")
        for target in (self.owner, second, self.admin):
            for name, data in (("account_status", {"active": "0"}), ("account_reset", {})):
                self.assertEqual(self.client.post(reverse(f"panel:{name}", args=[target.pk]), data).status_code, 403)
            for name in ("employee_detail", "employee_edit"):
                self.assertEqual(self.client.get(reverse(f"panel:{name}", args=[target.pk])).status_code, 404)
            self.assertEqual(self.client.post(reverse("panel:administrator_edit", args=[target.pk]), {"role": "SUPER_ADMIN"}).status_code, 403)
        for name in ("administrators", "administrator_create"):
            self.assertEqual(self.client.get(reverse(f"panel:{name}")).status_code, 403)
        self.assertEqual(self.client.post(reverse("panel:administrator_create"), {"full_name": "X", "email": "x@x.test", "role": "SUPER_ADMIN"}).status_code, 403)
        self.assertTrue(all(u.is_active and u.check_password("pw") for u in User.objects.admins()))

    def test_extra_form_values_give_no_privileges(self):
        extra = {"role": "SUPER_ADMIN", "is_superuser": "1", "is_staff": "1", "password": "x"}
        self.create(**extra)
        user = User.objects.get(email="cara@x.test")
        self.client.post(reverse("panel:employee_edit", args=[user.pk]), {"employee_id": "EMP001", "username": "cara", "full_name": "C", "email": "cara@x.test", "is_active": "1", **extra})
        user.refresh_from_db()
        self.assertEqual((user.full_name, user.role, user.is_superuser, user.is_staff, user.has_usable_password()), ("C", "EMPLOYEE", False, False, False))

    def test_employees_manage_nobody(self):
        self.client.force_login(self.ann)
        for name, args in (("employees", []), ("employee_create", []), ("employee_edit", [self.ann.pk]), ("employee_detail", [self.ann.pk]), ("administrators", []), ("audit_log", []), ("settings", [])):
            self.assertEqual(self.client.get(reverse(f"panel:{name}", args=args)).status_code, 403, name)
        self.assertEqual(self.create().status_code, 403)
        for name in ("account_reset", "account_status", "employee_release"):
            self.assertEqual(self.client.post(reverse(f"panel:{name}", args=[self.bob.pk])).status_code, 403)

    def test_the_super_admin_manages_administrators(self):
        self.client.force_login(self.owner)
        response = self.client.post(reverse("panel:administrator_create"), {"full_name": "Nina", "email": "nina@x.test", "role": "ADMIN"})
        nina = User.objects.get(email="nina@x.test")
        self.assertEqual((nina.role, nina.is_superuser, nina.state, nina.username), ("ADMIN", False, "invited", None))
        self.assertRedirects(self.set_password(response.context["link"]), reverse("login"))
        self.client.post(reverse("panel:administrator_edit", args=[nina.pk]), {"full_name": "Nina", "email": "nina@x.test", "role": "SUPER_ADMIN"})
        self.assertEqual(AuditLog.objects.get(action="account.updated").metadata["changes"], {"Role": ["ADMIN", "SUPER_ADMIN"]})
        self.assertContains(self.client.get(reverse("panel:audit_log")), "ADMIN → SUPER_ADMIN")
        self.client.post(reverse("panel:account_status", args=[nina.pk]), {"active": "0"})
        self.assertFalse(self.login("nina@x.test"))
        self.assertEqual(self.client.post(reverse("panel:account_status", args=[self.owner.pk]), {"active": "0"}).status_code, 403)
        self.assertEqual(set(AuditLog.objects.filter(actor=self.owner).values_list("action", flat=True)), {"account.created", "account.updated", "account.deactivated"})


class UsernameMigrationTests(AppTestCase):
    def test_existing_employees_get_a_username(self):
        migration = import_module("accounts.migrations.0002_username_and_department")
        for number, (name, email) in enumerate([("Ann", "ann2@x.test"), ("José Núñez", "j@x.test"), ("अनन्या", "ananya.d@x.test"), ("Bo", "bo@x.test")]):
            EmployeeProfile.objects.create(user=User.objects.create_user(email, "pw", full_name=name), employee_id=f"M{number}")
        kept = User.objects.create_user("kept@x.test", "pw", full_name="Kept", username="kept.name")
        migration.give_usernames(apps, None)
        names = dict(User.objects.values_list("email", "username"))
        self.assertEqual({k: v for k, v in names.items() if v}, {
            "ann@x.test": "ann", "bob@x.test": "bob", "ann2@x.test": "ann2", "j@x.test": "jose.nunez",
            "ananya.d@x.test": "user.ananyad", "bo@x.test": "user.bo", "kept@x.test": "kept.name"})
        self.assertTrue(User.objects.get(pk=kept.pk).check_password("pw"))
