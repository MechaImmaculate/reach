from datetime import timedelta

from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.comms import services as comms
from apps.comms.models import Message
from apps.core.ids import short_code
from apps.facilities.access import facility_ids_for
from apps.facilities.models import Role

from .models import Concern, ConcernDecision

S = Concern.Status
A = ConcernDecision.Action

TRANSITIONS = {
    S.OPEN: (S.IN_REVIEW, S.AWAITING_INFO, S.ACTIONED, S.CLOSED),
    S.IN_REVIEW: (S.AWAITING_INFO, S.ACTIONED, S.CLOSED),
    S.AWAITING_INFO: (S.IN_REVIEW, S.ACTIONED, S.CLOSED),
    S.ACTIONED: (S.CLOSED, S.IN_REVIEW),
    S.CLOSED: (),
}
# Concern status each decision moves to. [J] revisit with the clinical reviewer.
ACTION_TARGET = {
    A.CLASSIFY: S.IN_REVIEW, A.CONFIRM: S.IN_REVIEW, A.OVERRIDE: S.IN_REVIEW,
    A.REQUEST_INFO: S.AWAITING_INFO, A.CALL: S.ACTIONED, A.ESCALATE: S.IN_REVIEW,
    A.ACKNOWLEDGE: S.IN_REVIEW, A.REFER: S.ACTIONED, A.CLOSE: S.CLOSED,
}


class IllegalTransition(Exception):
    pass


def _require_clinician(user, facility_id):
    profile = getattr(user, "provider_profile", None)
    if not (profile and profile.clinical_privileges):
        raise PermissionDenied("Only verified providers with clinical privileges can decide on concerns.")
    if not facility_ids_for(user, [Role.CLINICIAN]).filter(facility_id=facility_id).exists():
        raise PermissionDenied("Not a clinician at this concern's facility.")


@transaction.atomic
def record_decision(concern_id, provider, action, *, suggestion=None, final_category=None,
                    rationale="", call_session=None, consultation=None, occurred_at=None):
    """The only way a clinical decision is written. Sets first_response_at on the first PROVIDER decision."""
    concern = Concern.objects.select_for_update().get(pk=concern_id)
    _require_clinician(provider, concern.assigned_facility_id)
    action = A(action)
    if action == A.OVERRIDE and not rationale.strip():
        raise ValueError("An override needs a rationale.")
    if action in (A.CONFIRM, A.OVERRIDE) and suggestion is None:
        raise ValueError("Confirm/override must reference the suggestion.")
    if suggestion is not None and suggestion.concern_id != concern.id:
        raise ValueError("Suggestion belongs to a different concern.")

    target = ACTION_TARGET[action]
    if target != concern.status and target not in TRANSITIONS[concern.status]:
        raise IllegalTransition(f"{concern.status} -> {target} (action {action})")

    at = occurred_at or timezone.now()
    decision = ConcernDecision.objects.create(
        concern=concern, provider=provider, action=action, suggestion=suggestion,
        final_category=final_category, rationale=rationale, call_session=call_session,
        consultation=consultation, occurred_at=at,
    )
    concern.status = target
    if concern.first_response_at is None:
        concern.first_response_at = at
    if concern.assigned_to_id is None:
        concern.assigned_to = provider
    concern.save(update_fields=["status", "first_response_at", "assigned_to", "updated_at"])
    return decision


def record_provider_message(concern_id, message):
    """Call after a PROVIDER-sent outbound message to the mother. Automated messages (system sender,
    including the urgent safety instruction) never count: the target must not measure our own auto-reply."""
    if message.sender_kind != message.SenderKind.PROVIDER or message.direction != message.Direction.OUT:
        return False
    return bool(
        Concern.objects.filter(pk=concern_id, mother_id=message.conversation.mother_id,
                               first_response_at__isnull=True)
        .update(first_response_at=message.occurred_at)
    )


OPEN_STATUSES = ("open", "in_review", "awaiting_info")
MAX_TEXT = 1000
MAX_PER_HOUR = 5  # [J] flood guard; a mother in distress is told to go to a facility, not to keep typing


@transaction.atomic
def submit_concern(mother, text, *, channel, submitted_via, chw=None, kind=Concern.Kind.CONCERN, client_uuid=None):
    """One door for concerns, from a mother's web page or from a CHW on her behalf. Returns (concern, created).

    No consent gate [J]: a mother (or her CHW) contacting the clinic must never be blocked by paperwork.
    A new message on an unresolved concern joins it instead of opening a second one, so the queue holds
    one unit of review per problem, and an awaiting-info concern goes back to in_review.
    Software never decides priority here: no suggestion is created.
    """
    text = (text or "").strip()
    if not text:
        raise ValueError("Please write a short message.")
    if len(text) > MAX_TEXT:
        raise ValueError(f"Please keep the message under {MAX_TEXT} characters.")
    if client_uuid:
        existing = Concern.objects.filter(client_uuid=client_uuid).first()
        if existing:
            return existing, False
    episode = mother.episodes.filter(status__in=["active", "delivered", "postnatal"]).order_by("-registered_at").first()
    facility = episode.facility if episode else mother.registered_facility
    now = timezone.now()
    recent = Message.objects.filter(conversation__mother=mother, direction="in", occurred_at__gte=now - timedelta(hours=1)).count()
    if recent >= MAX_PER_HOUR:
        raise ValueError("Several messages were sent in the last hour. If it is urgent, call your clinic or go to the nearest health facility.")

    conv = comms.open_conversation(mother, facility, episode)
    msg = comms.record_inbound(conv, text, channel=channel, sender_kind="chw" if chw else "mother", sender_user=chw,
                               language=mother.preferred_language)
    open_concern = (Concern.objects.select_for_update()
                    .filter(mother=mother, assigned_facility=facility, status__in=OPEN_STATUSES)
                    .order_by("-submitted_at").first())
    if open_concern:
        fields = []
        if open_concern.status == S.AWAITING_INFO:
            open_concern.status, fields = S.IN_REVIEW, ["status"]
        if open_concern.conversation_id is None:
            open_concern.conversation, fields = conv, fields + ["conversation"]
        if fields:
            open_concern.save(update_fields=fields + ["updated_at"])
        return open_concern, False
    for _ in range(3):
        try:
            with transaction.atomic():
                c = Concern.objects.create(
                    short_code=short_code("C"), kind=kind, mother=mother, episode=episode, conversation=conv,
                    source_message=msg, channel=channel, submitted_via=submitted_via, submitted_by_chw=chw,
                    client_uuid=client_uuid, assigned_facility=facility, status=S.OPEN, submitted_at=now)
            return c, True
        except IntegrityError:
            if client_uuid and Concern.objects.filter(client_uuid=client_uuid).exists():
                return Concern.objects.get(client_uuid=client_uuid), False
    raise RuntimeError("Could not allocate a concern code.")


@transaction.atomic
def reply_to_mother(concern_id, provider, body):
    """A verified clinician's in-app reply. Counts as the first provider response (never an automated message)."""
    body = (body or "").strip()
    if not body:
        raise ValueError("Write a reply first.")
    concern = Concern.objects.select_for_update().select_related("mother").get(pk=concern_id)
    _require_clinician(provider, concern.assigned_facility_id)
    if concern.status == S.CLOSED:
        raise IllegalTransition("closed")
    conv = concern.conversation
    if conv is None:
        conv = comms.open_conversation(concern.mother, concern.assigned_facility, concern.episode)
        concern.conversation = conv
        concern.save(update_fields=["conversation", "updated_at"])
    msg = comms.send_in_app(conv, body, sender_user=provider, language=concern.mother.preferred_language)
    record_provider_message(concern.pk, msg)
    return msg