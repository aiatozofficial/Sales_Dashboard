import re
import unicodedata

from django.db import migrations, models
from django.db.models.functions import Lower


def give_usernames(apps, schema_editor):
    """Every employee without a username gets one from their name. Nothing else about the account changes."""
    User, Profile = apps.get_model("accounts", "User"), apps.get_model("accounts", "EmployeeProfile")
    taken = {value.lower() for value in Profile.objects.values_list("employee_id", flat=True)}
    taken |= {value.lower() for value in User.objects.exclude(username=None).values_list("username", flat=True)}
    for user in User.objects.filter(role="EMPLOYEE", username=None).order_by("pk"):
        plain = unicodedata.normalize("NFKD", user.full_name).encode("ascii", "ignore").decode().lower()
        base = ".".join(re.findall(r"[a-z0-9]+", plain))[:40].strip(".")
        if len(base) < 3:
            base = ("user." + "".join(re.findall(r"[a-z0-9]+", user.email.split("@")[0].lower())))[:40].strip(".")
        name, number = base, 2
        while name in taken:
            name, number = f"{base}{number}", number + 1
        taken.add(name)
        User.objects.filter(pk=user.pk).update(username=name)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0001_initial")]

    operations = [
        migrations.AddField("user", "username", models.CharField(blank=True, max_length=50, null=True, unique=True)),
        migrations.AddField("employeeprofile", "department", models.CharField(blank=True, max_length=100)),
        migrations.RunPython(give_usernames, migrations.RunPython.noop),
        migrations.AddConstraint("user", models.UniqueConstraint(Lower("username"), name="user_username_ci_unique")),
    ]
