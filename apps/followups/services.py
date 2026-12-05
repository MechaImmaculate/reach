from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from apps.facilities.access import facility_ids_for
from apps.facilities.models import Role

from .models import FollowUpEvent, FollowUpTask

S = FollowUpTask.Status

TRANSITIONS = {
    S.PENDING: (S.ASSIGNED,),
    S.ASSIGNED: (S.IN_PROGRESS,),
    S.IN_PROGRESS: (S.COMPLETED, S.UNABLE, S.CANCELLED),
    S.UNABLE: (S.PENDING,),
    S.COMPLETED: (),
    S.CANCELLED: (),
}

_NEEDS_NOTE = {S.COMPLETED, S.UNABLE, S.CANCELLED}


class IllegalTransition(Exception):
    pass


def _require_task_access(user, task):
    at_facility = facility_ids_for(user, [Role.CLINICIAN]).filter(facility_id=task.facility_id).exists()
    if not at_facility:
        at_facility = (
            task.assigned_user_id == user.pk
            and facility_ids_for(user, [Role.CHW]).filter(facility_id=task.facility_id).exists()
        )
    if not at_facility:
        raise PermissionDenied("You cannot update this follow-up task.")


@transaction.atomic
def transition(task_id, actor, to_status, note=""):
    task = FollowUpTask.objects.select_for_update().get(pk=task_id)
    _require_task_access(actor, task)

    target = S(to_status)
    current = S(task.status)
    if target not in TRANSITIONS[current]:
        raise IllegalTransition(f"{current} -> {target}")

    note = (note or "").strip()
    if target in _NEEDS_NOTE and not note:
        raise ValueError("Add a short note explaining the task outcome.")

    occurred_at = timezone.now()
    FollowUpEvent.objects.create(
        task=task,
        to_status=target,
        actor=actor,
        note=note,
        occurred_at=occurred_at,
    )
    task.status = target
    if target in _NEEDS_NOTE:
        task.outcome = note
    elif target == S.PENDING:
        task.outcome = ""
    task.save(update_fields=["status", "outcome", "updated_at"])
    return task
