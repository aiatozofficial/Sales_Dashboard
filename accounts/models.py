from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.db import models
from django.db.models.functions import Lower


class UserQuerySet(models.QuerySet):
    def employees(self):
        return self.filter(role=User.Role.EMPLOYEE)

    def admins(self):
        return self.exclude(role=User.Role.EMPLOYEE)

    def active(self):
        return self.filter(is_active=True)


class UserManager(BaseUserManager.from_queryset(UserQuerySet)):
    def create_user(self, email, password=None, **extra):
        if not email:
            raise ValueError("An email address is required.")
        user = self.model(email=email, **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **extra):
        extra.update(role=User.Role.SUPER_ADMIN, is_superuser=True, is_staff=True)
        return self.create_user(email, password, **extra)


class User(AbstractUser):
    class Role(models.TextChoices):
        SUPER_ADMIN = "SUPER_ADMIN", "Super Admin"
        ADMIN = "ADMIN", "Admin"
        EMPLOYEE = "EMPLOYEE", "Employee"

    # Employees sign in with their email address, username or employee ID; administrators may leave it empty.
    username = models.CharField(max_length=50, unique=True, null=True, blank=True)
    first_name = None
    last_name = None
    full_name = models.CharField("name", max_length=150)
    email = models.EmailField("email address", unique=True)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.EMPLOYEE, db_index=True)
    must_change_password = models.BooleanField(default=False)

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]
    objects = UserManager()

    class Meta:
        ordering = ["full_name"]
        constraints = [
            models.UniqueConstraint(Lower("email"), name="user_email_ci_unique"),
            models.UniqueConstraint(Lower("username"), name="user_username_ci_unique"),
        ]

    def save(self, *args, **kwargs):
        self.email = self.email.strip().lower()
        self.username = (self.username or "").strip().lower() or None
        super().save(*args, **kwargs)

    def __str__(self):
        return self.full_name

    def get_full_name(self):
        return self.full_name

    def get_short_name(self):
        return self.full_name.split(" ")[0]

    @property
    def initials(self):
        parts = self.full_name.split()
        return "".join(p[0] for p in (parts[:1] + parts[1:][-1:])).upper()

    @property
    def staff_id(self):
        """The employee ID, or nothing for administrators."""
        profile = getattr(self, "profile", None)
        return profile.employee_id if profile else ""

    @property
    def state(self):
        """active, inactive, or invited while the password has not been set."""
        if not self.is_active:
            return "inactive"
        return "active" if self.has_usable_password() else "invited"

    @property
    def password_state(self):
        """none, temporary (set by an administrator, replaced at the first sign-in) or own."""
        if not self.has_usable_password():
            return "none"
        return "temporary" if self.must_change_password else "own"

    @property
    def password_state_label(self):
        return {"none": "Password not set", "temporary": "Temporary password", "own": "Password set"}[self.password_state]

    @property
    def is_employee(self):
        return self.role == self.Role.EMPLOYEE

    @property
    def is_admin(self):
        return self.role in (self.Role.ADMIN, self.Role.SUPER_ADMIN)

    @property
    def is_super_admin(self):
        return self.role == self.Role.SUPER_ADMIN


class EmployeeProfile(models.Model):
    """Employment details. Account status lives on User.is_active."""

    user = models.OneToOneField(User, on_delete=models.PROTECT, related_name="profile")
    employee_id = models.CharField("employee ID", max_length=20, unique=True)
    phone = models.CharField(max_length=20, blank=True)
    department = models.CharField(max_length=100, blank=True)
    designation = models.CharField(max_length=100, blank=True)
    joining_date = models.DateField(null=True, blank=True)
    # Position in the automatic distribution rotation: the sequence number of the last lead this
    # employee received automatically. The lowest number is served first when workloads tie.
    rotation_seq = models.PositiveBigIntegerField(default=0, editable=False)

    class Meta:
        ordering = ["employee_id"]
        constraints = [models.UniqueConstraint(Lower("employee_id"), name="employee_id_ci_unique")]

    def __str__(self):
        return f"{self.employee_id} - {self.user.full_name}"
