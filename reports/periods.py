"""Date ranges used by dashboards, performance pages and reports."""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from django import forms
from django.db.models import Q
from django.utils import timezone

from accounts.forms import DateInput, StyledFormMixin


@dataclass(frozen=True)
class Period:
    """Inclusive local dates. None means unbounded."""

    start: date | None = None
    end: date | None = None
    label: str = "All time"

    @staticmethod
    def _midnight(day):
        return timezone.make_aware(datetime.combine(day, time.min))

    def q(self, field):
        query = Q()
        if self.start:
            query &= Q(**{f"{field}__gte": self._midnight(self.start)})
        if self.end:
            query &= Q(**{f"{field}__lt": self._midnight(self.end + timedelta(days=1))})
        return query

    def previous(self):
        """The same number of days just before, or the month before a whole month. None without a start."""
        if self.start is None:
            return None
        end = self.end or timezone.localdate()
        before = self.start - timedelta(days=1)
        if self.start.day == 1 and end + timedelta(days=1) == (self.start + timedelta(days=31)).replace(day=1):
            return Period(before.replace(day=1), before)
        return Period(self.start - (end - self.start) - timedelta(days=1), before)

    def __str__(self):
        if not self.start and not self.end:
            return self.label
        if self.start == self.end:
            return f"{self.start:%d %b %Y}"
        start = f"{self.start:%d %b %Y}" if self.start else "Start"
        end = f"{self.end:%d %b %Y}" if self.end else "today"
        return f"{start} to {end}"


PRESETS = [
    ("today", "Today"), ("7d", "Last 7 days"), ("30d", "Last 30 days"), ("month", "This month"),
    ("last_month", "Last month"), ("90d", "Last 90 days"), ("year", "This year"), ("all", "All time"),
    ("custom", "Custom range"),
]


def preset_period(name):
    today = timezone.localdate()
    label = dict(PRESETS)[name]
    if name == "today":
        return Period(today, today, label)
    if name in ("7d", "30d", "90d"):
        return Period(today - timedelta(days=int(name[:-1]) - 1), today, label)
    if name == "month":
        return Period(today.replace(day=1), today, label)
    if name == "last_month":
        last = today.replace(day=1) - timedelta(days=1)
        return Period(last.replace(day=1), last, label)
    if name == "year":
        return Period(today.replace(month=1, day=1), today, label)
    return Period()


class PeriodForm(StyledFormMixin, forms.Form):
    """Reads ?period=…&start=…&end=…. Always yields a usable period."""

    default = "30d"
    period = forms.ChoiceField(required=False, choices=PRESETS)
    start = forms.DateField(required=False, label="From", widget=DateInput())
    end = forms.DateField(required=False, label="To", widget=DateInput())

    def __init__(self, data, *args, default=None, **kwargs):
        self.default = default or self.default
        data = data.copy()
        if not data.get("period"):
            data["period"] = "custom" if data.get("start") or data.get("end") else self.default
        super().__init__(data, *args, **kwargs)

    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end") and data["start"] > data["end"]:
            self.add_error("end", "The end date is before the start date.")
        return data

    def get_period(self):
        if not self.is_valid():
            return preset_period(self.default)
        data = self.cleaned_data
        if data["period"] == "custom":
            return Period(data["start"], data["end"])
        return preset_period(data["period"])
