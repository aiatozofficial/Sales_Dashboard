"""Cleaning rules shared by the manual lead form and the importer."""
import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from .models import Lead, Priority

PHONE_CHARACTERS = re.compile(r"^\+?[\d\s().\-/]+$")


def phone_key(value):
    """Reduce a phone number to comparable digits. Raises ValidationError if it isn't a phone number."""
    value = str(value or "").strip()
    if not value:
        raise ValidationError("Phone number is missing")
    if re.search(r"\d[eE]\+?\d", value):
        raise ValidationError("Phone number was saved in scientific notation; format the column as text")
    if not PHONE_CHARACTERS.match(value):
        raise ValidationError("Phone number contains characters that are not allowed")
    digits = re.sub(r"\D", "", value)
    national, code = settings.NATIONAL_NUMBER_LENGTH, settings.DEFAULT_COUNTRY_CODE
    if digits.startswith("00"):
        digits = digits[2:]
    if code and digits.startswith(code) and len(digits) == len(code) + national:
        digits = digits[len(code):]
    elif digits.startswith("0") and len(digits) == national + 1:
        digits = digits[1:]
    if not 7 <= len(digits) <= 15:
        raise ValidationError("Phone number must have between 7 and 15 digits")
    if len(set(digits)) == 1:
        raise ValidationError("Phone number is a placeholder")
    return digits


def clean_priority(value):
    value = str(value or "").strip().lower()
    if not value:
        return Priority.MEDIUM
    aliases = {
        "high": Priority.HIGH, "h": Priority.HIGH, "hot": Priority.HIGH, "urgent": Priority.HIGH, "1": Priority.HIGH,
        "medium": Priority.MEDIUM, "m": Priority.MEDIUM, "normal": Priority.MEDIUM, "warm": Priority.MEDIUM,
        "2": Priority.MEDIUM, "low": Priority.LOW, "l": Priority.LOW, "cold": Priority.LOW, "3": Priority.LOW,
    }
    if value not in aliases:
        raise ValidationError(f"Priority “{value}” is not High, Medium or Low")
    return aliases[value]


TEXT_FIELDS = ["customer_name", "company_name", "source", "city", "product"]


def clean_lead_row(values):
    """Validate one imported row. Returns (cleaned dict, list of problems)."""
    cleaned, problems = {}, []
    for name in TEXT_FIELDS:
        text = " ".join(str(values.get(name, "")).split())
        limit = Lead._meta.get_field(name).max_length
        if len(text) > limit:
            problems.append(f"{Lead._meta.get_field(name).verbose_name.capitalize()} is longer than {limit} characters")
        cleaned[name] = text
    if not cleaned["customer_name"]:
        problems.append("Customer name is missing")

    cleaned["phone"] = str(values.get("phone", "")).strip()
    try:
        cleaned["phone_key"] = phone_key(cleaned["phone"])
        if len(cleaned["phone"]) > 30:
            raise ValidationError("Phone number is too long")
    except ValidationError as error:
        problems.append(error.message)

    cleaned["email"] = str(values.get("email", "")).strip().lower()
    if cleaned["email"]:
        try:
            validate_email(cleaned["email"])
        except ValidationError:
            problems.append(f"Email “{cleaned['email']}” is not valid")

    try:
        cleaned["priority"] = clean_priority(values.get("priority"))
    except ValidationError as error:
        problems.append(error.message)
    cleaned["remarks"] = str(values.get("remarks", "")).strip()
    return cleaned, problems
