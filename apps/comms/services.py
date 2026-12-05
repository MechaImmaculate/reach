from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.consent.models import Purpose
from apps.consent.services import require_consent

from .models import Conversation, Message, MessageDeliveryEvent

# Channels that need the mother's SMS consent. Voice and consultations are gated in their own services.
_CHANNEL_CONSENT = {Message.Channel.SMS: Purpose.SMS, Message.Channel.USSD: Purpose.SMS}


@transaction.atomic
def queue_outbound(conversation, body, *, channel, purpose=Message.Purpose.GENERAL,
                   sender_kind=Message.SenderKind.SYSTEM, sender_user=None, template=None,
                   in_reply_to=None, language="", idempotency_key=None):
    """Create an outbound message in 'queued'. Never marks anything sent: only a provider
    callback can move it past 'submitted'. Dispatch to the gateway is a worker's job (next step)."""
    if idempotency_key:
        existing = Message.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return existing
    needed = _CHANNEL_CONSENT.get(channel)
    if needed:
        require_consent(conversation.mother_id, needed)  # strict: no exemption, see open question
    now = timezone.now()
    msg = Message.objects.create(
        conversation=conversation, direction=Message.Direction.OUT, channel=channel,
        sender_kind=sender_kind, sender_user=sender_user, purpose=purpose, body=body,
        language=language, template=template, in_reply_to=in_reply_to,
        idempotency_key=idempotency_key, latest_status=Message.Status.QUEUED,
        latest_status_at=now, occurred_at=now,
    )
    MessageDeliveryEvent.objects.create(message=msg, status=Message.Status.QUEUED, occurred_at=now)
    return msg


@transaction.atomic
def apply_delivery_event(message_id, status, occurred_at, *, provider_status_raw="",
                         error_code="", webhook_event=None):
    """Always record the event (history is complete). Advance latest_status only to a strictly higher
    rank, so a late 'sent' can never overwrite 'delivered'. Returns (event, advanced)."""
    if status not in Message.STATUS_RANK:
        raise ValueError(f"Unknown delivery status: {status!r}")
    msg = Message.objects.select_for_update().get(pk=message_id)
    event = MessageDeliveryEvent.objects.create(
        message=msg, status=status, occurred_at=occurred_at,
        provider_status_raw=provider_status_raw, error_code=error_code, webhook_event=webhook_event,
    )
    advanced = Message.STATUS_RANK[status] > Message.STATUS_RANK[msg.latest_status]
    if advanced:
        msg.latest_status, msg.latest_status_at = status, occurred_at
        msg.save(update_fields=["latest_status", "latest_status_at"])
    return event, advanced


def open_conversation(mother, facility, episode=None):
    """The one open conversation between a mother and a facility (DB-enforced); created on first use."""
    conv = Conversation.objects.filter(mother=mother, facility=facility, status="open").first()
    if conv:
        return conv
    try:
        with transaction.atomic():
            return Conversation.objects.create(mother=mother, facility=facility, episode=episode,
                                               status="open", opened_at=timezone.now())
    except IntegrityError:  # lost a race with another request
        return Conversation.objects.get(mother=mother, facility=facility, status="open")


@transaction.atomic
def record_inbound(conversation, body, *, channel, sender_kind, sender_user=None,
                   purpose=Message.Purpose.CONCERN, language="", idempotency_key=None):
    """A message FROM a mother (web) or on her behalf (CHW). No consent gate: she is contacting us."""
    if idempotency_key:
        existing = Message.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return existing
    now = timezone.now()
    msg = Message.objects.create(
        conversation=conversation, direction=Message.Direction.IN, channel=channel, sender_kind=sender_kind,
        sender_user=sender_user, purpose=purpose, body=body, language=language, idempotency_key=idempotency_key,
        latest_status=Message.Status.RECEIVED, latest_status_at=now, occurred_at=now)
    MessageDeliveryEvent.objects.create(message=msg, status=Message.Status.RECEIVED, occurred_at=now)
    Conversation.objects.filter(pk=conversation.pk).update(last_message_at=now)
    return msg


@transaction.atomic
def send_in_app(conversation, body, *, sender_user, purpose=Message.Purpose.CONCERN, in_reply_to=None, language=""):
    """A provider's reply shown inside the mother's dashboard. Marked delivered at once because
    in-app 'delivery' means it is stored where she will see it; it is NOT a read receipt."""
    msg = queue_outbound(conversation, body, channel=Message.Channel.WEB, purpose=purpose,
                         sender_kind=Message.SenderKind.PROVIDER, sender_user=sender_user,
                         in_reply_to=in_reply_to, language=language)
    now = timezone.now()
    apply_delivery_event(msg.pk, Message.Status.DELIVERED, now, provider_status_raw="in_app")
    Conversation.objects.filter(pk=conversation.pk).update(last_message_at=now)
    msg.refresh_from_db()
    return msg