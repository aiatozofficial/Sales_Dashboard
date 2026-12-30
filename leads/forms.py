import re

from django import forms
from django.db.models import Count, Exists, OuterRef, Q

from accounts.forms import DateInput, StyledFormMixin
from accounts.models import User
from activities.models import FollowUp
from reports import metrics
from reports.periods import Period

from .importing import IMPORT_FIELDS
from .models import CLOSED_STATUSES, STAGES, Lead, LeadImportBatch, LeadStatus, Priority
from .validation import phone_key


def search_leads(leads, text):
    """Filter a lead queryset by customer name, email, company, phone, phone digits, or LD- code."""
    text = (text or "").replace("\x00", "").strip()
    if not text:
        return leads
    query = Q(customer_name__icontains=text) | Q(email__icontains=text) | Q(company_name__icontains=text) | Q(phone__icontains=text)
    digits = re.sub(r"\D", "", text)
    if len(digits) >= 4:
        query |= Q(phone_key__contains=digits[-10:])
    if match := re.fullmatch(r"(?:LD-?)?0*(\d{1,9})", text, re.IGNORECASE):
        query |= Q(pk=int(match.group(1)))
    return leads.filter(query)


def source_choices():
    values = Lead.objects.exclude(source="").order_by("source").values_list("source", flat=True).distinct()
    return [(value, value) for value in values]


NO_SOURCE = "__none__"  # the choice for leads without a recorded source


class LeadForm(StyledFormMixin, forms.ModelForm):
    class Meta:
        model = Lead
        fields = ["customer_name", "phone", "email", "company_name", "source", "city", "product", "priority", "remarks"]
        widgets = {"remarks": forms.Textarea(attrs={"rows": 3})}

    def clean_phone(self):
        value = self.cleaned_data["phone"].strip()
        self.instance.phone_key = phone_key(value)
        match = Lead.all_objects.filter(phone_key=self.instance.phone_key).exclude(pk=self.instance.pk).first()
        if match:
            raise forms.ValidationError(f"This phone number already belongs to lead {match.code}{self._removed_note(match)}.")
        return value

    def clean_email(self):
        value = self.cleaned_data["email"].strip().lower()
        match = Lead.all_objects.filter(email=value).exclude(pk=self.instance.pk).first() if value else None
        if match:
            raise forms.ValidationError(f"This email already belongs to lead {match.code}{self._removed_note(match)}.")
        return value

    @staticmethod
    def _removed_note(lead):
        return ", which was deleted from the dashboard. A Super Admin can restore it" if lead.removed_at else ""


class LeadFilterForm(StyledFormMixin, forms.Form):
    """Search and filters of the lead lists. Invalid values are ignored rather than shown as errors."""

    q = forms.CharField(required=False, label="Search", widget=forms.TextInput(attrs={"type": "search", "placeholder": "Name, phone, email, company or lead ID"}))
    status = forms.ChoiceField(required=False, choices=[
        ("", "All statuses"), ("OPEN", "All open"), *((key, f"{name} (all)") for key, name, codes in STAGES if len(codes) > 1), *LeadStatus.choices,
    ])
    priority = forms.ChoiceField(required=False, choices=[("", "All priorities"), *Priority.choices])
    source = forms.ChoiceField(required=False)
    employee = forms.ChoiceField(required=False)
    created_from = forms.DateField(required=False, label="Received from", widget=DateInput())
    created_to = forms.DateField(required=False, label="Received to", widget=DateInput())
    batch = forms.ModelChoiceField(
        queryset=LeadImportBatch.objects.filter(status=LeadImportBatch.Status.COMPLETED),
        required=False, empty_label="Any", label="Import",
    )
    attention = forms.ChoiceField(required=False, label="Situation", choices=[
        ("", "Any"), ("no_contact", "No first contact"), ("stagnant", "Stagnant"), ("follow_up", "Follow-up scheduled"),
    ])
    # Behind the figures of the analytics: leads that moved to a status in a period, credited to their owner at that moment
    became = forms.ChoiceField(required=False, widget=forms.HiddenInput, choices=[("", ""), ("QUALIFIED", "Qualified"), ("CONVERTED", "Converted"), ("LOST", "Lost or Not Interested"), ("INVALID", "Invalid")])
    since = forms.DateField(required=False, widget=forms.HiddenInput)
    until = forms.DateField(required=False, widget=forms.HiddenInput)
    credited = forms.ModelChoiceField(queryset=User.objects.employees(), required=False, widget=forms.HiddenInput)

    ADMIN_ONLY = ["source", "employee", "batch", "attention", "became", "since", "until", "credited"]

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        if user.is_admin:
            self.fields["source"].choices = [("", "All sources"), *source_choices(), (NO_SOURCE, "Not recorded")]
            people = [(str(u.pk), str(u) + ("" if u.is_active else " (inactive)")) for u in User.objects.employees()]
            self.fields["employee"].choices = [("", "All employees"), ("none", "Unassigned"), *people]
        else:
            for name in self.ADMIN_ONLY:
                del self.fields[name]

    def apply(self, leads):
        self.is_valid()
        data = self.cleaned_data
        if text := data.get("q"):
            leads = search_leads(leads, text)
        if data.get("status") == "OPEN":
            leads = leads.open()
        elif data.get("status"):
            leads = leads.filter(status__in=next((codes for key, _, codes in STAGES if key == data["status"]), [data["status"]]))
        if data.get("priority"):
            leads = leads.filter(priority=data["priority"])
        if data.get("source"):
            leads = leads.filter(source="" if data["source"] == NO_SOURCE else data["source"])
        if data.get("employee") == "none":
            leads = leads.unassigned()
        elif data.get("employee"):
            leads = leads.filter(assigned_to=data["employee"])
        if data.get("created_from"):
            leads = leads.filter(created_at__date__gte=data["created_from"])
        if data.get("created_to"):
            leads = leads.filter(created_at__date__lte=data["created_to"])
        if data.get("batch"):
            leads = leads.filter(import_batch=data["batch"])
        if data.get("attention") == "follow_up":
            leads = leads.open().filter(Exists(FollowUp.objects.pending().filter(lead=OuterRef("pk"))))
        elif data.get("attention"):
            leads = leads.stagnant() if data["attention"] == "stagnant" else leads.without_first_contact()
        if data.get("became"):
            moved = metrics.moves(data["became"], Period(data.get("since"), data.get("until")), data.get("credited"))
            leads = leads.filter(pk__in=moved.order_by().values("lead"))
        return leads

    def became_label(self):
        """What the hidden fields ask for, as text for the filter chip."""
        data = self.cleaned_data
        if not data.get("became"):
            return ""
        parts = [dict(self.fields["became"].choices)[data["became"]], str(Period(data.get("since"), data.get("until"), "at any time"))]
        return ", ".join(parts + ([f"credited to {data['credited']}"] if data.get("credited") else []))

    def tabs(self, leads):
        """Quick views by status and owner. The counts respect every other filter."""
        status, employee = self.data.get("status") or None, self.data.get("employee") or None
        others = {name: value for name, value in self.data.items() if name not in ("status", "employee")}
        is_open = ~Q(status__in=CLOSED_STATUSES)
        counts = LeadFilterForm(others, user=self.user).apply(leads).aggregate(
            every=Count("pk"), open=Count("pk", filter=is_open), new=Count("pk", filter=Q(status=LeadStatus.NEW)),
            converted=Count("pk", filter=Q(status=LeadStatus.CONVERTED)),
            unassigned=Count("pk", filter=is_open & Q(assigned_to__isnull=True)),
        )
        tabs = [("All", "every", None, None), ("Open", "open", "OPEN", None), ("New", "new", "NEW", None), ("Converted", "converted", "CONVERTED", None)]
        if self.user.is_admin:
            tabs.insert(1, ("Unassigned", "unassigned", "OPEN", "none"))
        return [
            {"label": label, "count": counts[key], "status": s, "employee": e, "active": (s, e) == (status, employee)}
            for label, key, s, e in tabs
        ]


class UploadForm(StyledFormMixin, forms.Form):
    file = forms.FileField(label="Excel or CSV file", widget=forms.FileInput(attrs={"accept": ".xlsx,.csv"}))
    default_source = forms.CharField(
        required=False, max_length=100, label="Lead source for rows without one",
        widget=forms.TextInput(attrs={"placeholder": "For example: Trade fair"}),
    )


class MappingForm(StyledFormMixin, forms.Form):
    def __init__(self, *args, batch, **kwargs):
        super().__init__(*args, **kwargs)
        columns = [("", "Not in this file")] + [(str(i), name) for i, name in enumerate(batch.headers)]
        for name, (label, required, _) in IMPORT_FIELDS.items():
            self.fields[name] = forms.ChoiceField(
                label=label, required=required, choices=columns, initial=str(batch.column_mapping.get(name, "")),
                widget=forms.Select(attrs={"class": "form-select"}),
                error_messages={"required": "Choose the column that holds this."},
            )

    def clean(self):
        data = super().clean()
        used = {}
        for name, value in list(data.items()):
            if value and value in used:
                self.add_error(name, f"This column is already used for {IMPORT_FIELDS[used[value]][0].lower()}.")
            used.setdefault(value, name)
        return data

    @property
    def mapping(self):
        return {name: int(value) for name, value in self.cleaned_data.items() if value}


class EmployeeChoiceField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, user):
        return f"{user.full_name} ({user.profile.employee_id})"


class DistributionForm(StyledFormMixin, forms.Form):
    batch = forms.ModelChoiceField(
        queryset=LeadImportBatch.objects.filter(status=LeadImportBatch.Status.COMPLETED),
        required=False, empty_label="Any", label="Import batch",
    )
    source = forms.ChoiceField(required=False)
    priority = forms.ChoiceField(required=False, choices=[("", "Any"), *Priority.choices])
    limit = forms.IntegerField(required=False, min_value=1, label="Maximum number of leads",
                               widget=forms.NumberInput(attrs={"placeholder": "All"}))
    employees = EmployeeChoiceField(
        queryset=User.objects.none(), widget=forms.CheckboxSelectMultiple,
        error_messages={"required": "Select at least one employee."},
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["source"].choices = [("", "Any"), *source_choices()]
        self.fields["employees"].queryset = User.objects.employees().active().select_related("profile").annotate(
            open_leads=Count("leads", filter=Q(leads__removed_at__isnull=True) & ~Q(leads__status__in=CLOSED_STATUSES)),
        ).order_by("full_name")

    def lead_ids(self):
        """Oldest leads first, high priority before the rest, so everyone gets a similar mix."""
        data = self.cleaned_data
        leads = Lead.objects.unassigned().open()
        if data["batch"]:
            leads = leads.filter(import_batch=data["batch"])
        for name in ("source", "priority"):
            if data[name]:
                leads = leads.filter(**{name: data[name]})
        rank = {Priority.HIGH: 0, Priority.MEDIUM: 1, Priority.LOW: 2}
        rows = sorted(leads.order_by("created_at", "pk").values_list("pk", "priority"), key=lambda row: rank[row[1]])
        return [pk for pk, _ in rows][: data["limit"]]


class AssignForm(forms.Form):
    """Bulk assignment from the lead list. The selection itself is checked in the view."""

    employee = forms.ModelChoiceField(queryset=User.objects.none(), required=False, empty_label="Choose an employee")
    note = forms.CharField(required=False, max_length=255)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["employee"].queryset = User.objects.employees().active()
        self.fields["employee"].widget.attrs.update({"class": "form-select form-select-sm", "required": True})
        self.fields["note"].widget.attrs.update({"class": "form-control form-control-sm", "placeholder": "Note (optional)"})
