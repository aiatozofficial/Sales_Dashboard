"""Assignment and distribution. All changes of lead ownership go through this module."""
import heapq
from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from accounts.models import EmployeeProfile, User
from activities.models import FollowUp
from audit.services import record

from .models import Lead, LeadAssignment

CHUNK = 1000


def _chunks(items):
    for start in range(0, len(items), CHUNK):
        yield items[start:start + CHUNK]


def _hand_over_follow_ups(lead_ids, new_owner_id, actor, now):
    """Close pending follow-ups of the old owner and, if there is a new owner, reopen them there."""
    pending = list(FollowUp.objects.pending().filter(lead_id__in=lead_ids))
    if not pending:
        return
    status = FollowUp.Status.TRANSFERRED if new_owner_id else FollowUp.Status.CANCELLED
    remark = "Lead reassigned" if new_owner_id else "Lead returned to the unassigned pool"
    FollowUp.objects.filter(pk__in=[item.pk for item in pending]).update(
        status=status, closed_at=now, closed_by=actor, closing_remarks=remark
    )
    if new_owner_id:
        FollowUp.objects.bulk_create(
            [
                FollowUp(lead_id=item.lead_id, employee_id=new_owner_id, due_at=item.due_at,
                         remarks=item.remarks, created_by=actor)
                for item in pending
            ]
        )


def _set_owner(lead_ids, employee, *, actor, method=None, note=""):
    """Move leads to an employee, or to the pool when employee is None. Must run in a transaction."""
    now, moved = timezone.now(), 0
    for chunk in _chunks(sorted(lead_ids)):
        owners = dict(
            Lead.objects.select_for_update().filter(pk__in=chunk).order_by("pk").values_list("pk", "assigned_to_id")
        )
        target = employee.pk if employee else None
        changing = [pk for pk, owner in owners.items() if owner != target]
        LeadAssignment.objects.filter(lead_id__in=changing, ended_at__isnull=True).update(ended_at=now, ended_by=actor)
        if employee:
            LeadAssignment.objects.bulk_create(
                [
                    LeadAssignment(lead_id=pk, employee=employee, previous_employee_id=owners[pk],
                                   assigned_by=actor, method=method, note=note, assigned_at=now)
                    for pk in changing
                ]
            )
        Lead.objects.filter(pk__in=changing).update(assigned_to=employee, updated_at=now)
        _hand_over_follow_ups(changing, target, actor, now)
        moved += len(changing)
    return moved


def _lock_active_employee(employee_id):
    employee = User.objects.select_for_update().filter(pk=employee_id).first()
    if employee is None or not employee.is_employee or not employee.is_active:
        raise ValidationError("Leads can only be assigned to active employees.")
    return employee


@transaction.atomic
def assign_leads(lead_ids, employee, *, actor, note="", request=None):
    """Manual assignment or reassignment. Returns how many leads changed owner."""
    employee = _lock_active_employee(employee.pk)
    moved = _set_owner(lead_ids, employee, actor=actor, method=LeadAssignment.Method.MANUAL, note=note)
    if moved:
        record(actor, "leads.assigned", employee, f"Assigned {moved} lead(s) to {employee}",
               metadata={"count": moved, "note": note}, request=request)
    return moved


@transaction.atomic
def unassign_leads(lead_ids, *, actor, request=None):
    moved = _set_owner(lead_ids, None, actor=actor)
    if moved:
        record(actor, "leads.unassigned", None, f"Returned {moved} lead(s) to the unassigned pool",
               metadata={"count": moved}, request=request)
    return moved


@transaction.atomic
def remove_leads(lead_ids, *, actor, batch=None, request=None):
    """Take imported leads off the dashboard. Only the mark is set: the records and their history stay as they are."""
    now = timezone.now()
    removed = sum(
        Lead.objects.filter(pk__in=chunk, import_batch__isnull=False).update(removed_at=now, removed_by=actor)
        for chunk in _chunks(lead_ids)
    )
    if removed:
        origin = f" of import {batch}" if batch else ""
        record(actor, "leads.removed", batch, f"Deleted {removed} imported lead(s){origin} from the dashboard. The records are kept.",
               metadata={"count": removed}, request=request)
    return removed


@transaction.atomic
def restore_leads(lead_ids, *, actor, request=None):
    """Put removed leads back on the dashboard, with the owner, status and follow-ups they had."""
    restored = sum(
        Lead.all_objects.filter(pk__in=chunk, removed_at__isnull=False).update(removed_at=None, removed_by=None)
        for chunk in _chunks(lead_ids)
    )
    if restored:
        record(actor, "leads.restored", None, f"Restored {restored} lead(s) to the dashboard", metadata={"count": restored}, request=request)
    return restored


@dataclass
class Share:
    employee: User
    workload: int
    lead_ids: list = field(default_factory=list)

    @property
    def count(self):
        return len(self.lead_ids)

    @property
    def new_workload(self):
        return self.workload + self.count


def plan_distribution(lead_ids, employees):
    """Hand each lead to the employee with the fewest open leads.

    Ties go to whoever has waited longest since their last automatic lead, so the employees who
    get the remainder change from one run to the next. Returns a list of Share.
    """
    if not employees:
        raise ValidationError("Select at least one active employee.")
    workloads = dict(
        Lead.objects.open().filter(assigned_to__in=employees).order_by()
        .values_list("assigned_to").annotate(Count("pk"))
    )
    shares = {user.pk: Share(user, workloads.get(user.pk, 0)) for user in employees}
    heap = [(share.workload, share.employee.profile.rotation_seq, pk) for pk, share in shares.items()]
    heapq.heapify(heap)
    sequence = max(EmployeeProfile.objects.values_list("rotation_seq", flat=True), default=0)
    for lead_id in lead_ids:
        load, _, pk = heap[0]
        sequence += 1
        shares[pk].lead_ids.append(lead_id)
        heapq.heapreplace(heap, (load + 1, sequence, pk))
        shares[pk].employee.profile.rotation_seq = sequence
    return sorted(shares.values(), key=lambda share: share.employee.full_name)


def plan_signature(shares):
    """Identifies a plan, so that confirming can detect that the situation has changed."""
    return ";".join(f"{s.employee.pk}:{s.workload}:{s.count}" for s in sorted(shares, key=lambda s: s.employee.pk))


class PlanChanged(Exception):
    pass


def eligible_employees(employee_ids=None):
    users = User.objects.employees().active().select_related("profile")
    return users if employee_ids is None else users.filter(pk__in=employee_ids)


@transaction.atomic
def distribute(lead_ids, employee_ids, *, expected_signature, actor, request=None):
    """Carry out an automatic distribution exactly as previewed, or raise PlanChanged."""
    # Locking the employees serialises simultaneous distributions.
    list(User.objects.select_for_update().filter(pk__in=employee_ids).order_by("pk").values_list("pk"))
    free = set()
    for chunk in _chunks(lead_ids):
        free.update(
            Lead.objects.select_for_update().unassigned().open().filter(pk__in=chunk).order_by("pk")
            .values_list("pk", flat=True)
        )
    if len(free) != len(lead_ids):
        raise PlanChanged
    shares = plan_distribution(lead_ids, list(eligible_employees(employee_ids)))
    if plan_signature(shares) != expected_signature:
        raise PlanChanged
    for share in shares:
        if share.lead_ids:
            _set_owner(share.lead_ids, share.employee, actor=actor, method=LeadAssignment.Method.AUTO)
            share.employee.profile.save(update_fields=["rotation_seq"])
    record(actor, "leads.distributed", None, f"Distributed {len(lead_ids)} lead(s) among {len(shares)} employee(s)",
           metadata={share.employee.email: share.count for share in shares}, request=request)
    return shares
