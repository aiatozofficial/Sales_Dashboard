from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, F, Q
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.template.defaultfilters import pluralize
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.permissions import admin_required, super_admin_required
from activities.actions import handle_lead_post, lead_context
from audit.services import record
from config.web import active_filter_chips, apply_sort, paginate, render_results
from leads import importing
from leads.forms import AssignForm, DistributionForm, LeadFilterForm, LeadForm, MappingForm, UploadForm, search_leads
from leads.models import CLOSED_STATUSES, Lead, LeadImportBatch, LeadImportRow, Priority
from leads.services import (
    PlanChanged, assign_leads, distribute, eligible_employees, plan_distribution, plan_signature, remove_leads, restore_leads, unassign_leads,
)
from reports import catalog
from reports.exporters import FORMATS, TooManyRows, export, to_xlsx

LEAD_SORTS = {
    "name": "customer_name",
    "status": "status",
    "priority": "priority",
    "owner": "assigned_to__full_name",
    "created": "created_at",
    "follow_up": "next_follow_up_at",
}


def _filtered(request, data=None):
    form = LeadFilterForm(request.GET if data is None else data, user=request.user)
    return form, form.apply(Lead.objects.visible_to(request.user))


def _lead_chips(request, form):
    form.is_valid()
    data = form.cleaned_data
    status_labels = dict(form.fields["status"].choices) if "status" in form.fields else {}
    employee_labels = dict(form.fields["employee"].choices) if "employee" in form.fields else {}
    return active_filter_chips(request, [
        ("q", "Search", data.get("q")),
        ("status", "Status", status_labels.get(data.get("status"), "") if data.get("status") else ""),
        ("employee", "Owner", employee_labels.get(data.get("employee"), "") if data.get("employee") else ""),
        ("priority", "Priority", Priority(data["priority"]).label if data.get("priority") else ""),
        ("source", "Source", dict(form.fields["source"].choices).get(data.get("source"), "") if data.get("source") else ""),
        ("created_from", "From", data.get("created_from")),
        ("created_to", "To", data.get("created_to")),
        ("batch", "Import", data.get("batch")),
        ("attention", "Situation", dict(form.fields["attention"].choices).get(data.get("attention"), "") if data.get("attention") else ""),
        ("became", "Moved to", form.became_label()),
    ])


@admin_required
def leads(request):
    form, items = _filtered(request)
    items = items.select_related("assigned_to").with_next_follow_up()
    items, sort = apply_sort(request, items, LEAD_SORTS)
    page = paginate(request, items)
    return render_results(request, "panel/leads.html", {
        "form": form, "page": page, "tabs": form.tabs(Lead.objects.visible_to(request.user)), "formats": FORMATS,
        "assign_form": AssignForm(auto_id="assign_%s"), "assign_query": request.GET.urlencode(),
        "waiting": Lead.objects.unassigned().open().count(), "sort": sort, "chips": _lead_chips(request, form),
    })


@admin_required
def lead_export(request):
    file_format = request.GET.get("format")
    if file_format not in FORMATS:
        return HttpResponseBadRequest("Unknown format")
    form, items = _filtered(request)
    if form.errors:  # an ignored filter would export more than was asked for
        messages.error(request, "One of the filters isn't valid. Nothing was downloaded.")
        return redirect("panel:leads")
    report = catalog.lead_export(items, "Leads", "Filtered lead list")
    try:
        response = export(report, file_format)
    except TooManyRows as error:
        messages.error(request, str(error))
        return redirect(f"{reverse('panel:leads')}?{request.GET.urlencode()}")
    record(request.user, "report.downloaded", None, f"Downloaded the filtered lead list ({file_format})",
           metadata={"filters": request.GET.dict()}, request=request)
    return response


@admin_required
def lead_create(request):
    form = LeadForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.instance.created_by = request.user
        lead = form.save()
        record(request.user, "lead.created", lead, f"Created lead {lead}", request=request)
        messages.success(request, f"Lead {lead.code} created.")
        return redirect("panel:lead_detail", pk=lead.pk)
    return render(request, "panel/form.html", {"form": form, "title": "Add lead", "back": "panel:leads", "submit": "Create lead"})


@admin_required
def lead_edit(request, pk):
    lead = get_object_or_404(Lead, pk=pk)
    before = {name: str(getattr(lead, name)) for name in LeadForm.Meta.fields}
    form = LeadForm(request.POST or None, instance=lead)
    if request.method == "POST" and form.is_valid():
        # Never write status or owner from here: those have their own audited paths.
        lead.save(update_fields=[*LeadForm.Meta.fields, "phone_key", "updated_at"])
        changes = {name: [before[name], str(getattr(lead, name))] for name in form.changed_data}
        record(request.user, "lead.updated", lead, f"Edited lead {lead}", metadata=changes, request=request)
        messages.success(request, "Lead details saved.")
        return redirect("panel:lead_detail", pk=pk)
    return render(request, "panel/form.html", {"form": form, "title": f"Edit {lead.code}", "back": "panel:leads", "submit": "Save changes"})


@admin_required
def lead_detail(request, pk):
    lead = get_object_or_404(Lead.objects.select_related("assigned_to", "import_batch", "created_by"), pk=pk)
    saved, forms = handle_lead_post(request, lead)
    if saved:
        return redirect("panel:lead_detail", pk=pk)
    return render(request, "panel/lead_detail.html", {
        **lead_context(lead), **forms, "assign_form": AssignForm(auto_id="assign_%s"),
    })


def _ticked(request):
    return [int(value) for value in request.POST.getlist("leads") if value.isdecimal()]


def _selected(request):
    """The ticked leads, or every lead that matches the current filters."""
    if request.POST.get("all_matching") == "1":
        filters, items = _filtered(request)
        return [] if filters.errors else list(items.order_by().values_list("pk", flat=True))
    return _ticked(request)


@admin_required
@require_POST
def lead_assign(request):
    """Assign or unassign ticked leads, or every lead that matches the current filters."""
    back = request.POST.get("next", "")
    lead_id = back if back.isdecimal() else None
    query = "" if lead_id else request.META.get("QUERY_STRING", "")
    if lead_id:
        target = reverse("panel:lead_detail", args=[lead_id])
    else:
        target = f"{reverse('panel:distribution_manual' if back == 'distribution' else 'panel:leads')}?{query}"

    ids = _selected(request)
    form = AssignForm(request.POST)
    if not ids:
        messages.error(request, "Select at least one lead.")
    elif request.POST.get("action") == "unassign":
        moved = unassign_leads(ids, actor=request.user, request=request)
        messages.success(request, f"{moved} lead{pluralize(moved)} returned to the unassigned pool.")
    elif not form.is_valid() or not form.cleaned_data["employee"]:
        messages.error(request, "Choose an active employee.")
    else:
        employee = form.cleaned_data["employee"]
        try:
            moved = assign_leads(ids, employee, actor=request.user, note=form.cleaned_data["note"], request=request)
            same = len(ids) - moved
            messages.success(request, f"{moved} lead{pluralize(moved)} assigned to {employee}." + (f" {same} already belonged to them." if same else ""))
        except ValidationError as error:
            messages.error(request, error.messages[0])
    return redirect(target)


@super_admin_required
@require_POST
def lead_remove(request):
    """Delete the selected imported leads from the dashboard. Their records stay in the database."""
    ids = _selected(request)
    if not ids:
        messages.error(request, "Select at least one lead.")
    else:
        removed = remove_leads(ids, actor=request.user, request=request)
        if removed:
            messages.success(request, f"{removed} lead{pluralize(removed)} deleted from the dashboard. The records are kept in the database.")
        if kept := len(ids) - removed:
            messages.warning(request, f"{kept} lead{pluralize(kept)} not deleted, because only imported leads can be.")
    return redirect(f"{reverse('panel:leads')}?{request.META.get('QUERY_STRING', '')}")


def _distribution_context(request):
    """The figures above both ways of distributing, and the import being distributed, if any."""
    number = request.POST.get("batch") or request.GET.get("batch") or ""
    batch = LeadImportBatch.objects.filter(status=LeadImportBatch.Status.COMPLETED, pk=number).first() if number.isdecimal() else None
    waiting = Lead.objects.unassigned().open()
    total = waiting.count()
    return {"batch": batch, "figures": {
        "imported": Lead.objects.filter(import_batch__isnull=False).count(), "waiting": total,
        "waiting_note": f"{waiting.filter(import_batch=batch).count()} from this import" if batch else "",
        "employees": eligible_employees().count(), "held": Lead.objects.open().filter(assigned_to__isnull=False).count(),
    }}


@admin_required
def distribution_manual(request):
    """Pick unassigned leads by hand. The ticked leads are assigned by lead_assign."""
    filters = request.GET.copy()
    filters["employee"], filters["status"] = "none", "OPEN"
    form, items = _filtered(request, filters)
    items = items.select_related("assigned_to").with_next_follow_up()
    items, sort = apply_sort(request, items, LEAD_SORTS)
    page = paginate(request, items)
    return render_results(request, "panel/distribution_manual.html", {
        **_distribution_context(request), "form": form, "page": page,
        "assign_form": AssignForm(auto_id="assign_%s"), "assign_query": filters.urlencode(), "sort": sort,
    })


@admin_required
def distribution(request):
    """Step 1: choose leads and employees. Step 2: preview. Step 3: confirm the same plan."""
    context = _distribution_context(request)
    if request.method != "POST":
        form = DistributionForm(initial={
            "employees": eligible_employees(), "batch": context["batch"],
        })
        return render(request, "panel/distribution.html", {**context, "form": form})
    form = DistributionForm(request.POST)
    context["form"] = form
    if form.is_valid():
        ids = form.lead_ids()
        employees = list(form.cleaned_data["employees"])
        if not ids:
            form.add_error(None, "No unassigned leads match these choices.")
            return render(request, "panel/distribution.html", context)
        if request.POST.get("step") == "confirm":
            try:
                shares = distribute(
                    ids, [user.pk for user in employees], expected_signature=request.POST.get("signature", ""),
                    actor=request.user, request=request,
                )
            except PlanChanged:
                messages.warning(request, "Leads or workloads changed since the preview. Please check the updated plan.")
            else:
                receivers = sum(1 for s in shares if s.count)
                messages.success(request, f"{len(ids)} lead{pluralize(len(ids))} distributed among {receivers} employee{pluralize(receivers)}.")
                batch = form.cleaned_data["batch"]
                return redirect(reverse("panel:leads") + (f"?batch={batch.pk}" if batch else ""))
        shares = plan_distribution(ids, employees)
        context.update(shares=shares, total=len(ids), signature=plan_signature(shares), highest=max(s.new_workload for s in shares))
    return render(request, "panel/distribution.html", context)


# --- Imports ----------------------------------------------------------------


@admin_required
def imports(request):
    batches = LeadImportBatch.objects.select_related("uploaded_by").annotate(
        skipped=F("duplicate_count") + F("invalid_count"),
        waiting=Count("leads", filter=Q(leads__removed_at__isnull=True, leads__assigned_to__isnull=True) & ~Q(leads__status__in=CLOSED_STATUSES)),
        kept=Count("leads", filter=Q(leads__removed_at__isnull=True)), removed=Count("leads", filter=Q(leads__removed_at__isnull=False)),
    ).order_by("-uploaded_at")
    return render_results(request, "panel/imports.html", {
        "page": paginate(request, batches), "waiting": Lead.objects.unassigned().open().count(),
    })


@admin_required
def import_upload(request):
    form = UploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        try:
            batch = importing.create_batch(
                form.cleaned_data["file"], user=request.user, default_source=form.cleaned_data["default_source"].strip()
            )
        except importing.ImportProblem as error:
            form.add_error("file", str(error))
        else:
            return redirect("panel:import_mapping", pk=batch.pk)
    return render(request, "panel/import_upload.html", {"form": form, "fields": importing.IMPORT_FIELDS.values()})


@admin_required
def import_template(request):
    """Download a sample Excel template with all supported import columns."""
    sample = catalog.Report(
        title="Lead Import Template",
        columns=["Customer Name", "Phone Number", "Email", "Company Name", "Lead Source", "City", "Product or Service", "Priority", "Remarks"],
        source=[
            ["Aarav Mehta", "9876543210", "aarav.mehta@example.com", "Mehta Traders", "Website", "Mumbai", "Annual Plan", "High", "Requested pricing brochure"],
            ["Priya Nair", "+91 98111 22334", "priya.nair@example.com", "Bluepeak Interiors", "Trade fair", "Bengaluru", "Consultation", "Medium", "Interested in demo next week"],
        ],
    )
    return to_xlsx(sample, filename="lead-import-template")


@admin_required
def import_mapping(request, pk):
    batch = get_object_or_404(LeadImportBatch, pk=pk)
    if batch.status not in (batch.Status.MAPPING, batch.Status.PREVIEW):
        return redirect("panel:import_detail", pk=pk)
    form = MappingForm(request.POST or None, batch=batch)
    if request.method == "POST" and form.is_valid():
        try:
            importing.validate_batch(pk, form.mapping)
        except importing.ImportProblem as error:
            messages.error(request, str(error))
        return redirect("panel:import_detail", pk=pk)
    return render(request, "panel/import_mapping.html", {"batch": batch, "form": form, "sample": batch.rows.all()[:5]})


@admin_required
def import_detail(request, pk):
    """The preview before confirming, and the record of the import afterwards."""
    batch = get_object_or_404(LeadImportBatch.objects.select_related("uploaded_by"), pk=pk)
    if batch.status == batch.Status.MAPPING:
        return redirect("panel:import_mapping", pk=pk)
    Result = LeadImportRow.Result
    good = Result.IMPORTED if batch.status == batch.Status.COMPLETED else Result.VALID
    # Leads deleted from the dashboard leave this list too. The Super Admin finds them under Deleted leads.
    good_rows = batch.rows.filter(result=good, lead__removed_at__isnull=True)
    valid = good_rows.count()
    tabs = [
        {"key": good.value, "label": good.label, "count": valid},
        {"key": "DUPLICATE", "label": "Duplicates", "count": batch.duplicate_count},
        {"key": "INVALID", "label": "Invalid", "count": batch.invalid_count},
    ]
    show = request.GET.get("show")
    if show not in [tab["key"] for tab in tabs]:
        show = good.value
    rows = (good_rows if show == good.value else batch.rows.filter(result=show)).select_related("lead")
    return render_results(request, "panel/import_detail.html", {
        "batch": batch, "tabs": tabs, "show": show, "valid": valid, "page": paginate(request, rows, 50),
        "is_preview": batch.status == batch.Status.PREVIEW, "waiting": batch.leads.unassigned().open().count(),
        "kept": batch.leads.count(), "removed": Lead.all_objects.filter(import_batch=batch, removed_at__isnull=False).count(),
    })


@admin_required
@require_POST
def import_confirm(request, pk):
    get_object_or_404(LeadImportBatch, pk=pk)
    try:
        with transaction.atomic():
            batch = importing.confirm_batch(pk, user=request.user, request=request)
    except importing.ImportProblem as error:
        messages.error(request, str(error))
    except IntegrityError:
        messages.error(request, "Some of these leads were added by someone else a moment ago. Please confirm again.")
    else:
        messages.success(request, f"{batch.imported_count} lead{pluralize(batch.imported_count)} imported.")  # the result page leads on to distribution
    return redirect("panel:import_detail", pk=pk)


@admin_required
@require_POST
def import_cancel(request, pk):
    get_object_or_404(LeadImportBatch, pk=pk)
    try:
        importing.cancel_batch(pk, user=request.user, request=request)
        messages.success(request, "Import cancelled. No leads were added.")
    except importing.ImportProblem as error:
        messages.error(request, str(error))
    return redirect("panel:imports")


@super_admin_required
@require_POST
def import_remove(request, pk):
    """Delete all leads of one import from the dashboard. Their records stay in the database."""
    batch = get_object_or_404(LeadImportBatch, pk=pk)
    removed = remove_leads(list(batch.leads.order_by().values_list("pk", flat=True)), actor=request.user, batch=batch, request=request)
    if removed:
        messages.success(request, f"{removed} lead{pluralize(removed)} deleted from the dashboard. The records are kept in the database.")
    else:
        messages.error(request, "This import has no leads on the dashboard.")
    return redirect("panel:import_detail", pk=pk)


@super_admin_required
def import_removed(request):
    """The leads that were deleted from the dashboard, and the way back."""
    query, number = request.GET.get("q", ""), request.GET.get("batch", "")
    items = search_leads(Lead.all_objects.filter(removed_at__isnull=False), query)
    batch = get_object_or_404(LeadImportBatch, pk=number) if number.isdecimal() else None
    if batch:
        items = items.filter(import_batch=batch)
    if request.method == "POST":
        ids = list(items.order_by().values_list("pk", flat=True)) if request.POST.get("all_matching") == "1" else _ticked(request)
        restored = restore_leads(ids, actor=request.user, request=request)
        if restored:
            messages.success(request, f"{restored} lead{pluralize(restored)} restored to the dashboard.")
        else:
            messages.error(request, "Select at least one lead.")
        return redirect(request.get_full_path())
    items = items.select_related("assigned_to", "import_batch", "removed_by").order_by("-removed_at", "-pk")
    return render_results(request, "panel/import_removed.html", {"page": paginate(request, items), "q": query, "batch": batch})


@admin_required
def import_errors(request, pk):
    batch = get_object_or_404(LeadImportBatch, pk=pk)
    file_format = "csv" if request.GET.get("format") == "csv" else "xlsx"
    results = [LeadImportRow.Result.DUPLICATE, LeadImportRow.Result.INVALID]
    record(request.user, "report.downloaded", batch, f"Downloaded the error report of import {batch}", request=request)
    return export(catalog.batch_rows_report(batch, results), file_format)
