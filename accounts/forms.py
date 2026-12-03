import re

from django import forms
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm

from .models import EmployeeProfile, User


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
        label="Email or employee ID", max_length=254, widget=forms.TextInput(attrs={"autofocus": True, "autocomplete": "username"})
    )
    error_messages = {
        "invalid_login": "That email or employee ID and password don't match an active account.",
        "inactive": "This account is inactive.",
    }


class StyledPasswordChangeForm(StyledFormMixin, PasswordChangeForm):
    pass


class AccountForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = User
        fields = ["full_name", "email"]

    def clean_email(self):
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Another account already uses this email address.")
        return email


class AdminAccountForm(AccountForm):
    role = forms.ChoiceField(choices=[(User.Role.ADMIN, "Admin"), (User.Role.SUPER_ADMIN, "Super Admin")])

    class Meta(AccountForm.Meta):
        fields = ["full_name", "email", "role"]


def suggest_employee_id():
    numbers = [
        int(match.group(1))
        for value in EmployeeProfile.objects.values_list("employee_id", flat=True)
        if (match := re.fullmatch(r"EMP(\d+)", value, re.IGNORECASE))
    ]
    return f"EMP{max(numbers, default=0) + 1:03d}"


class EmployeeForm(AccountForm):
    """Edits a User together with its EmployeeProfile."""

    employee_id = forms.CharField(label="Employee ID", max_length=20)
    phone = forms.CharField(max_length=20, required=False)
    designation = forms.CharField(max_length=100, required=False)
    joining_date = forms.DateField(required=False, widget=DateInput())

    PROFILE_FIELDS = ["employee_id", "phone", "designation", "joining_date"]
    field_order = ["employee_id", "full_name", "email", "phone", "designation", "joining_date"]

    def __init__(self, *args, **kwargs):
        instance = kwargs.get("instance")
        initial = kwargs.setdefault("initial", {})
        if instance and instance.pk:
            for name in self.PROFILE_FIELDS:
                initial.setdefault(name, getattr(instance.profile, name))
        else:
            initial.setdefault("employee_id", suggest_employee_id())
            initial.setdefault("designation", "Sales Executive")
        super().__init__(*args, **kwargs)

    def clean_employee_id(self):
        value = self.cleaned_data["employee_id"].strip().upper()
        if EmployeeProfile.objects.filter(employee_id__iexact=value).exclude(user_id=self.instance.pk).exists():
            raise forms.ValidationError("This employee ID is already in use.")
        return value
