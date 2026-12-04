from django import forms
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm, SetPasswordForm
from django.core.validators import RegexValidator

from .models import EmployeeProfile, User
from .services import name_in_use, next_employee_id


class StyledFormMixin:
    """Adds Bootstrap classes to every widget."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, (forms.CheckboxInput, forms.CheckboxSelectMultiple, forms.RadioSelect)):
                css = "form-check-input"
            elif isinstance(widget, forms.Select):
                css = "form-select"
            else:
                css = "form-control"
            widget.attrs["class"] = f"{widget.attrs.get('class', '')} {css}".strip()

    def full_clean(self):
        # Not in __init__: reading self.errors there would validate before subclasses set their choices.
        super().full_clean()
        for name in self.errors:
            if name in self.fields:
                self.fields[name].widget.attrs["class"] += " is-invalid"


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, attrs=None):
        super().__init__(attrs, format="%Y-%m-%d")


class DateTimeInput(forms.DateTimeInput):
    input_type = "datetime-local"

    def __init__(self, attrs=None):
        super().__init__(attrs, format="%Y-%m-%dT%H:%M")


class LoginForm(StyledFormMixin, AuthenticationForm):
    username = forms.CharField(
        label="Email, username or employee ID", max_length=254, widget=forms.TextInput(attrs={"autofocus": True, "autocomplete": "username"})
    )
    error_messages = {
        "invalid_login": "These details don't match an active account. Check them and try again.",
        "inactive": "This account is inactive.",
    }


class NewPasswordMixin(StyledFormMixin):
    """The rules themselves are AUTH_PASSWORD_VALIDATORS in the settings."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["new_password1"].help_text = "At least 10 characters. Avoid your name and common passwords."
        self.fields["new_password2"].label = "Repeat the new password"
        self.fields["new_password2"].help_text = ""


class StyledPasswordChangeForm(NewPasswordMixin, PasswordChangeForm):
    pass


class StyledSetPasswordForm(NewPasswordMixin, SetPasswordForm):
    pass


class AccountForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = User
        fields = ["full_name", "email"]
        labels = {"full_name": "Full name"}

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Another account already uses this email address.")
        return email


class AdminAccountForm(AccountForm):
    role = forms.ChoiceField(choices=[(User.Role.ADMIN, "Admin"), (User.Role.SUPER_ADMIN, "Super Admin")])

    class Meta(AccountForm.Meta):
        fields = ["full_name", "email", "role"]


class EmployeeForm(AccountForm):
    """Edits a User together with its EmployeeProfile. An empty employee ID or username is filled in when saving."""

    employee_id = forms.CharField(label="Employee ID", max_length=20, required=False, validators=[RegexValidator(
        r"^[A-Za-z0-9][A-Za-z0-9 /_.-]*$", "Use only letters, numbers and - _ . / in an employee ID.")])
    username = forms.CharField(max_length=40, min_length=3, required=False, validators=[RegexValidator(
        r"^[A-Za-z0-9][A-Za-z0-9_.-]*$", "Use only letters, numbers and - _ . in a username.")], widget=forms.TextInput(attrs={"autocomplete": "off", "autocapitalize": "none"}))
    phone = forms.CharField(max_length=20, required=False)
    department = forms.CharField(max_length=100, required=False)
    designation = forms.CharField(max_length=100, required=False)
    joining_date = forms.DateField(required=False, widget=DateInput())
    is_active = forms.TypedChoiceField(label="Account status", choices=[("1", "Active"), ("0", "Inactive")], coerce=lambda value: value == "1")

    PROFILE_FIELDS = ["employee_id", "phone", "department", "designation", "joining_date"]
    field_order = ["full_name", "employee_id", "email", "phone", "department", "designation", "joining_date", "username", "is_active"]

    class Meta(AccountForm.Meta):
        fields = ["full_name", "email", "username"]

    def __init__(self, *args, **kwargs):
        instance = kwargs.get("instance")
        initial = kwargs.setdefault("initial", {})
        if instance:
            initial.update({name: getattr(instance.profile, name) for name in self.PROFILE_FIELDS})
        initial["is_active"] = "0" if instance and not instance.is_active else "1"
        super().__init__(*args, **kwargs)
        self.fields["is_active"].help_text = "Inactive employees cannot sign in. Their records are kept."
        departments = EmployeeProfile.objects.exclude(department="").order_by("department").values_list("department", flat=True).distinct()
        self.fields["department"].suggestions = list(departments)  # a list to choose from, see partials/field.html
        self.fields["department"].widget.attrs["list"] = "id_department_list"
        if instance:
            self.fields["employee_id"].required = self.fields["username"].required = True
        else:
            following = next_employee_id()
            self.fields["employee_id"].widget.attrs["placeholder"] = following
            self.fields["employee_id"].help_text = f"Leave empty to use {following}."
            self.fields["username"].help_text = "Leave empty to create one from the name."

    def _free(self, value, message):
        """Employees sign in with either of the two, so a value may belong to only one person."""
        if name_in_use(value, except_user=self.instance.pk):
            raise forms.ValidationError(message)
        return value

    def clean_employee_id(self):
        return self._free(self.cleaned_data["employee_id"].strip().upper(), "This employee ID is already in use.")

    def clean_username(self):
        return self._free(self.cleaned_data["username"].strip().lower(), "This username is already in use.")
