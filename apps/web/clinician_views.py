"""Clinician workspace pages. Every query is scoped to the active facility and, for mother data,
to Mother.objects.visible_to(user). Reads of a mother's record are written to AccessLog."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import AccessLog
from apps.care.models import ClinicalObservation
from apps.comms.models import Consultation, Message
from apps.consent.models import Purpose
from apps.consent.services import current_status
from apps.followups import services as followup_svc
from apps.followups.models import FollowUpTask
from apps.mothers.models import Mother
from apps.triage import services as triage_svc
from apps.triage.models import Concern, ConcernCategory, ConcernSuggestion

from .access import workspace_required
from .views import _render

GROUPS = {"open": ["open", "in_review", "awaiting_info"], "actioned": ["actioned"], "closed": ["closed"]}
# Decisions offered in the UI. "refer", "escalate" and "acknowledge" arrive with the referral and escalation screens.
ACTIONS = [
    ("classify", "Record my classification"), ("confirm", "Confirm the software's suggestion"),
    ("override", "Override the software's suggestion"), ("request_info", "Ask for more information"),
    ("call", "I have called the mother"), ("close", "Close this concern"),
]


def _log(request, mother, resource, facility, purpose="care"):
    AccessLog.objects.create(actor=request.user, mother=mother, facility=facility, resource=resource,
                             purpose=purpose, occurred_at=timezone.now())


def _page(request, qs, per=25):
    page = Paginator(qs, per).get_page(request.GET.get("page"))
    q = request.GET.copy()
    q.pop("page", None)
    return page, q.urlencode()


def _visible_ids(request):
    return Mother.objects.visible_to(request.user).values("pk")


# ---------------------------------------------------------------- review queue
@workspace_required("clinician")
def queue(request):
    fac = request.active_facility
    show = request.GET.get("show", "open")
    show = show if show in GROUPS else "open"
    qs = (Concern.objects.filter(assigned_facility=fac, status__in=GROUPS[show]).select_related("mother")
          .prefetch_related(Prefetch("suggestions", ConcernSuggestion.objects.filter(is_shadow=False).order_by("-occurred_at"),
                                     to_attr="visible_suggestions"))
          .order_by("submitted_at"))  # oldest first: software never reorders or hides concerns
    page, qstr = _page(request, qs)
    counts = {k: Concern.objects.filter(assigned_facility=fac, status__in=v).count() for k, v in GROUPS.items()}
    return _render(request, template="web/clinician_queue.html", page=page, qstr=qstr, show=show, counts=counts)


@workspace_required("clinician")
def concern(request, pk):
    fac = request.active_facility
    c = get_object_or_404(Concern.objects.select_related("mother", "assigned_facility", "assigned_to"), pk=pk, assigned_facility=fac)
    suggestions = list(c.suggestions.filter(is_shadow=False).select_related("category").order_by("-occurred_at"))
    categories = list(ConcernCategory.objects.filter(is_active=True, is_clinically_approved=True).order_by("label_en"))
    if request.method == "POST":
        if request.POST.get("action") == "reply":
            try:
                triage_svc.reply_to_mother(c.pk, request.user, request.POST.get("body", ""))
                messages.success(request, "Your reply was sent to her dashboard.")
            except PermissionDenied as e:
                messages.error(request, str(e) or "You are not allowed to reply to this concern.")
            except triage_svc.IllegalTransition:
                messages.error(request, "This concern is closed.")
            except ValueError as e:
                messages.error(request, str(e))
            return redirect("web:clinician_concern", pk=c.pk)
        try:
            sug = next((s for s in suggestions if str(s.pk) == request.POST.get("suggestion")), None)
            cat = next((k for k in categories if str(k.pk) == request.POST.get("category")), None)
            triage_svc.record_decision(c.pk, request.user, request.POST.get("action", ""), suggestion=sug,
                                       final_category=cat, rationale=request.POST.get("rationale", ""))
            messages.success(request, "Your decision was recorded.")
        except PermissionDenied as e:
            messages.error(request, str(e) or "You are not allowed to decide on this concern.")
        except triage_svc.IllegalTransition:
            messages.error(request, "That decision is not allowed from the concern's current status.")
        except ValueError as e:
            messages.error(request, str(e) if "rationale" in str(e) or "suggestion" in str(e).lower() else "Please choose an action.")
        return redirect("web:clinician_concern", pk=c.pk)
    _log(request, c.mother, f"concern:{c.short_code}", fac)
    contact = c.mother.contacts.filter(active=True, is_primary=True).first()
    return _render(
        request, template="web/clinician_concern.html", c=c, suggestions=suggestions, contact=contact,
        decisions=c.decisions.select_related("provider", "final_category").order_by("occurred_at"),
        escalations=c.escalations.order_by("occurred_at"), actions=ACTIONS,
        thread=_thread(c), referrals=c.referrals.select_related("to_facility").order_by("-created_at"),
        categories=categories,
        can_open_record=Mother.objects.visible_to(request.user).filter(pk=c.mother_id).exists(),
        closed=c.status == "closed")


def _thread(c):
    if not c.conversation_id:
        return []
    msgs = list(Message.objects.filter(conversation_id=c.conversation_id).select_related("sender_user").order_by("occurred_at"))
    for m in msgs:
        m.who = ("The mother" if m.sender_kind == "mother" else "Community health worker" if m.sender_kind == "chw"
                 else (m.sender_user.full_name if m.sender_user else "Reach"))
    return msgs


# ---------------------------------------------------------------- mothers
@workspace_required("clinician")
def mothers(request):
    q = (request.GET.get("q") or "").strip()
    qs = Mother.objects.visible_to(request.user).select_related("registered_facility").order_by("-created_at", "pk")
    if q:  # names are encrypted, so search is by short code only
        qs = qs.filter(short_code__icontains=q)
    page, qstr = _page(request, qs)
    return _render(request, template="web/clinician_mothers.html", page=page, qstr=qstr, q=q)


@workspace_required("clinician")
def mother(request, pk):
    m = get_object_or_404(Mother.objects.visible_to(request.user), pk=pk)
    fac, now = request.active_facility, timezone.now()
    _log(request, m, "mother_record", fac)
    episode = m.episodes.exclude(status__in=["closed", "transferred", "lost_to_followup"]).order_by("-registered_at").first()
    obs = []
    if episode:
        seen = set()
        for o in ClinicalObservation.objects.filter(episode=episode, corrections__isnull=True).order_by("-occurred_at"):
            if o.code not in seen:
                seen.add(o.code)
                obs.append(o)
    contacts = [{"c": c, "masked": "•••• " + (c.value or "")[-3:]} for c in m.contacts.filter(active=True)]
    return _render(
        request, template="web/clinician_mother.html", m=m, episode=episode, observations=obs, contacts=contacts,
        newborns=list(episode.newborns.all()) if episode else [],
        plan=episode.care_plans.order_by("-version").first() if episode else None,
        appointments=m.appointments.select_related("facility").order_by("-scheduled_for")[:8],
        concerns=m.concerns.filter(assigned_facility=fac).order_by("-submitted_at")[:8],
        tasks=m.followup_tasks.filter(facility=fac).order_by("-due_at")[:8],
        grants=m.access_grants.filter(valid_from__lte=now).exclude(valid_to__lte=now).select_related("facility"),
        consents=[(label, current_status(m, value) or "never asked") for value, label in Purpose.choices],
        now=now)


# ---------------------------------------------------------------- follow-up tasks
def task_post(request):
    """Shared by the clinician and CHW task pages. Authorisation lives in followups.services.transition."""
    try:
        followup_svc.transition(request.POST.get("task", ""), request.user, request.POST.get("to", ""), request.POST.get("note", ""))
        messages.success(request, "Task updated.")
    except PermissionDenied as e:
        messages.error(request, str(e))
    except followup_svc.IllegalTransition:
        messages.error(request, "That change is not allowed for this task.")
    except (ValueError, ValidationError, FollowUpTask.DoesNotExist) as e:
        messages.error(request, str(e) if isinstance(e, ValueError) and "note" in str(e) else "Could not update that task.")


@workspace_required("clinician")
def followups(request):
    fac, now = request.active_facility, timezone.now()
    if request.method == "POST":
        task_post(request)
        return redirect(request.POST.get("back") or "web:clinician_followups")
    show = "done" if request.GET.get("show") == "done" else "open"
    statuses = FollowUpTask.OPEN_STATUSES if show == "open" else ("completed", "unable", "cancelled")
    qs = (FollowUpTask.objects.filter(facility=fac, status__in=statuses, mother__in=_visible_ids(request))
          .select_related("mother", "assigned_user").order_by("due_at" if show == "open" else "-due_at"))
    page, qstr = _page(request, qs)
    labels = dict(FollowUpTask.Status.choices)
    for t in page:
        t.mother_url = reverse("web:clinician_mother", args=[t.mother_id])
        t.overdue = t.status in FollowUpTask.OPEN_STATUSES and t.due_at < now
        t.next = [(s.value, labels[s.value]) for s in followup_svc.TRANSITIONS[followup_svc.S(t.status)]]
    return _render(request, template="web/clinician_followups.html", page=page, qstr=qstr, show=show)


# ---------------------------------------------------------------- consultations (read-only for now)
@workspace_required("clinician")
def consultations(request):
    fac = request.active_facility
    qs = (Consultation.objects.filter(facility=fac, mother__in=_visible_ids(request))
          .select_related("mother", "provider").order_by("-scheduled_at", "-created_at"))
    page, qstr = _page(request, qs)
    return _render(request, template="web/clinician_consultations.html", page=page, qstr=qstr)
