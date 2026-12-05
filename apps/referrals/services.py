from datetime import timedelta

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from apps.consent.models import Purpose
from apps.core.ids import short_code
from apps.facilities.access import facility_ids_for
from apps.facilities.models import FacilityServiceVerification, Role
from apps.consent.services import require_consent
from apps.mothers.models import MotherFacilityAccess

from .models import Referral, ReferralEvent

S = Referral.Status

TRANSITIONS = {
    S.DRAFT: (S.ISSUED,),
    S.ISSUED: (S.SENT, S.CANCELLED),
    S.SENT: (S.ACKNOWLEDGED, S.DECLINED, S.UNRESOLVED, S.CANCELLED),
    S.ACKNOWLEDGED: (S.ARRIVED, S.DECLINED, S.UNRESOLVED, S.CANCELLED),
    S.ARRIVED: (S.UNDER_ASSESSMENT,),
    S.UNDER_ASSESSMENT: (S.COMPLETED,),
    S.UNRESOLVED: (S.ACKNOWLEDGED, S.ARRIVED, S.COMPLETED, S.CANCELLED),  # late information arrives
    S.COMPLETED: (), S.CANCELLED: (), S.DECLINED: (),  # terminal; a declined referral is replaced, not edited
}
_TIMESTAMP = {S.ISSUED: "issued_at", S.ACKNOWLEDGED: "acknowledged_at",
              S.ARRIVED: "arrived_at", S.COMPLETED: "completed_at"}


class IllegalTransition(Exception):
    pass


def _validate_for_issue(ref):
    if ref.from_facility_id == ref.to_facility_id:
        raise ValueError("Cannot refer to the same facility.")
    v = ref.service_verification
    if v is not None:
        fs = v.facility_service
        if fs.facility_id != ref.to_facility_id or fs.service_id != ref.required_service_id:
            raise ValueError("Verification is not for the destination facility and required service.")
        if v.status not in ("available", "limited") and not ref.override_reason.strip():
            raise ValueError("Destination service is not verified available: an override reason is required.")
    elif not ref.override_reason.strip():
        raise ValueError("Unverified destination: an override reason is required.")
    # [J] emergency referrals are not blocked by missing facility-sharing consent. Confirm with legal review.
    if ref.priority != Referral.Priority.EMERGENCY:
        require_consent(ref.mother_id, Purpose.FACILITY_SHARING)


@transaction.atomic
def transition(referral_id, to_status, *, actor_kind, actor=None, channel="", note="",
               outcome="", occurred_at=None):
    ref = Referral.objects.select_for_update().select_related(
        "service_verification__facility_service").get(pk=referral_id)
    to_status = S(to_status)
    ReferralEvent.ActorKind(actor_kind)
    if to_status not in TRANSITIONS[ref.status]:
        raise IllegalTransition(f"{ref.status} -> {to_status}")
    at = occurred_at or timezone.now()

    if to_status == S.ISSUED:
        _validate_for_issue(ref)
    if to_status == S.COMPLETED:
        outcome = outcome or ref.outcome
        if not outcome.strip():
            raise ValueError("Completing a referral needs a documented outcome.")
        ref.outcome, ref.outcome_recorded_by = outcome, actor
    field = _TIMESTAMP.get(to_status)
    if field and getattr(ref, field) is None:
        setattr(ref, field, at)

    ReferralEvent.objects.create(referral=ref, from_status=ref.status, to_status=to_status,
                                 actor=actor, actor_kind=actor_kind, channel=channel,
                                 note=note, occurred_at=at)
    ref.status = to_status
    ref.save()
    _sync_access(ref, to_status, at, actor)
    return ref


def _sync_access(ref, to_status, at, actor):
    """Receiving facility sees the mother only for the life of the referral (data minimisation)."""
    if to_status == S.ISSUED:
        MotherFacilityAccess.objects.create(
            mother_id=ref.mother_id, facility_id=ref.to_facility_id, kind="referral", granted_by=actor,
            reason=f"Referral {ref.short_code}", source_type="referral", source_ref=ref.pk, valid_from=at)
        return
    open_grants = MotherFacilityAccess.objects.filter(
        source_type="referral", source_ref=ref.pk, valid_to__isnull=True)
    if to_status in (S.CANCELLED, S.DECLINED):
        open_grants.update(valid_to=timezone.now())
    elif to_status == S.COMPLETED:  # [J] grace period so the receiving team can finish documenting
        days = getattr(settings, "REACH_REFERRAL_ACCESS_GRACE_DAYS", 7)
        open_grants.update(valid_to=timezone.now() + timedelta(days=days))


# Who may move a referral, and from which side. The raw `transition()` above has no authorisation check
# by design (workers call it); every human path goes through `act()`.
OUT_ACTIONS = {S.SENT, S.CANCELLED, S.UNRESOLVED}
IN_ACTIONS = {S.ACKNOWLEDGED, S.DECLINED, S.ARRIVED, S.UNDER_ASSESSMENT, S.COMPLETED}
OUT_ROLES = [Role.CLINICIAN, Role.REFERRAL_COORDINATOR]
IN_ROLES = [Role.CLINICIAN, Role.REFERRAL_COORDINATOR, Role.FACILITY_ADMIN]
NEEDS_NOTE = {S.CANCELLED, S.DECLINED, S.UNRESOLVED}


def next_actions(user, ref):
    """Statuses this user may move `ref` to right now."""
    out = []
    for to in TRANSITIONS[S(ref.status)]:
        if to in OUT_ACTIONS:
            ok = facility_ids_for(user, OUT_ROLES).filter(facility_id=ref.from_facility_id).exists()
        elif to in IN_ACTIONS:
            ok = facility_ids_for(user, IN_ROLES).filter(facility_id=ref.to_facility_id).exists()
        else:
            ok = False
        if ok:
            out.append(to)
    return out


def act(referral_id, to_status, user, note="", outcome=""):
    ref = Referral.objects.get(pk=referral_id)
    to = S(to_status)
    if to not in (OUT_ACTIONS | IN_ACTIONS):
        raise PermissionDenied("This change cannot be made by hand.")
    if to in TRANSITIONS[S(ref.status)] and to not in next_actions(user, ref):
        raise PermissionDenied("You cannot make this change to this referral.")
    # An impossible move (not in TRANSITIONS) falls through to transition(), which raises IllegalTransition.
    if to in NEEDS_NOTE and not (note or "").strip():
        raise ValueError("Add a short note saying why.")
    kind = "provider" if to in OUT_ACTIONS else "receiving_facility"
    return transition(ref.pk, to, actor_kind=kind, actor=user, channel="manual" if to in OUT_ACTIONS else "portal",
                      note=(note or "").strip(), outcome=(outcome or "").strip())


@transaction.atomic
def create_and_issue(concern, provider, to_facility, service, priority, clinical_reason, override_reason=""):
    """Draft, validate and issue a referral from a concern, and record the clinician's REFER decision,
    all in one transaction: if any rule fails, nothing is written."""
    from apps.triage.services import _require_clinician, record_decision
    _require_clinician(provider, concern.assigned_facility_id)
    clinical_reason, override_reason = (clinical_reason or "").strip(), (override_reason or "").strip()
    if not clinical_reason:
        raise ValueError("Write the clinical reason for the referral.")
    priority = Referral.Priority(priority)  # ValueError if not one of the three
    verification = (FacilityServiceVerification.objects
                    .filter(facility_service__facility=to_facility, facility_service__service=service)
                    .order_by("-occurred_at", "-id").first())
    if verification is None and not override_reason:
        raise ValueError("This service has never been verified at the destination: give an override reason.")
    ref = Referral.objects.create(
        short_code=short_code("R"), mother=concern.mother, episode=concern.episode, concern=concern,
        from_facility=concern.assigned_facility, to_facility=to_facility, referring_provider=provider,
        required_service=service, service_verification=verification, override_reason=override_reason,
        clinical_reason=clinical_reason, priority=priority, status=S.DRAFT)
    ref = transition(ref.pk, S.ISSUED, actor_kind="provider", actor=provider, channel="portal")
    record_decision(concern.pk, provider, "refer", rationale=f"Referral {ref.short_code}")
    return ref