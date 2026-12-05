"""Community health worker workspace. A CHW sees only mothers currently assigned to her, through a limited
view: no observations, care plan or clinical notes. She can log visits and raise a concern on a mother's behalf."""
import uuid
from datetime import timedelta

from django.contrib import messages
from django.db import IntegrityError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone

from apps.appointments.models import Appointment
from apps.audit.models import AccessLog
from apps.chw.models import CHWAssignment, CommunityVisit
from apps.followups.models import FollowUpTask
from apps.mothers.models import Mother
from apps.triage import services as triage_svc

from .access import workspace_required
from .clinician_views import _page, task_post
from .views import _render


def _my_assignments(user):
    now = timezone.now()
    return (CHWAssignment.objects.filter(chw=user, valid_from__lte=now).filter(Q(valid_to__isnull=True) | Q(valid_to__gt=now))
            .select_related("mother", "community"))


@workspace_required("chw")
def overview(request):
    now, user = timezone.now(), request.user
    open_tasks = FollowUpTask.objects.filter(assigned_user=user, status__in=FollowUpTask.OPEN_STATUSES)
    tiles = [
        {"label": "Mothers assigned to me", "value": _my_assignments(user).count(), "url": reverse("web:chw_mothers")},
        {"label": "My open tasks", "value": open_tasks.count(), "url": reverse("web:chw_tasks")},
        {"label": "Overdue tasks", "value": open_tasks.filter(due_at__lt=now).count(), "url": reverse("web:chw_tasks"),
         "note": "Operational flag, not clinical urgency."},
        {"label": "Visits I logged this week", "value": CommunityVisit.objects.filter(
            assignment__chw=user, occurred_at__gte=now - timedelta(days=7)).count(), "url": reverse("web:chw_visits")},
    ]
    return _render(request, tiles=tiles)


@workspace_required("chw")
def mothers(request):
    now = timezone.now()
    asgs = list(_my_assignments(request.user).order_by("mother__short_code"))
    ids = [a.mother_id for a in asgs]
    next_visit = {}
    for a in Appointment.objects.filter(mother_id__in=ids, status__in=["scheduled", "confirmed"], scheduled_for__gte=now).order_by("scheduled_for"):
        next_visit.setdefault(a.mother_id, a.scheduled_for)
    last_seen = {}
    for v in CommunityVisit.objects.filter(assignment__in=asgs, outcome="seen").order_by("-occurred_at"):
        last_seen.setdefault(v.assignment_id, v.occurred_at)
    for a in asgs:
        a.next_clinic_visit, a.last_seen_at = next_visit.get(a.mother_id), last_seen.get(a.pk)
    return _render(request, template="web/chw_mothers.html", asgs=asgs)


@workspace_required("chw")
def mother(request, pk):
    m = get_object_or_404(Mother.objects.visible_to(request.user), pk=pk)
    asg = _my_assignments(request.user).filter(mother=m).first()
    if asg is None:  # visible_to already implies this; belt and braces
        return redirect("web:chw_mothers")
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "visit":
                outcome = request.POST.get("outcome", "")
                if outcome not in CommunityVisit.Outcome.values:
                    raise ValueError("Choose what happened on the visit.")
                try:
                    cu = uuid.UUID(request.POST.get("client_uuid", ""))
                except ValueError:
                    cu = None
                try:
                    CommunityVisit.objects.create(assignment=asg, outcome=outcome, notes=(request.POST.get("notes") or "").strip(),
                                                  client_uuid=cu, occurred_at=timezone.now())
                except IntegrityError:
                    pass  # same form submitted twice: already saved
                messages.success(request, "Visit saved.")
            elif action == "concern":
                try:
                    cu = uuid.UUID(request.POST.get("client_uuid", ""))
                except ValueError:
                    cu = None
                kind = "callback" if request.POST.get("kind") == "callback" else "concern"
                c, created = triage_svc.submit_concern(m, request.POST.get("text", ""), channel="chw", submitted_via="chw",
                                                       chw=request.user, kind=kind, client_uuid=cu)
                messages.success(request, ("Sent to the clinic" if created else "Added to the open concern at the clinic")
                                 + f" ({c.short_code}). A clinician will review it. If she needs urgent care, send her to the nearest health facility now.")
            else:
                raise ValueError("Unknown action.")
        except ValueError as e:
            messages.error(request, str(e))
        return redirect("web:chw_mother", pk=m.pk)
    AccessLog.objects.create(actor=request.user, mother=m, facility=request.active_facility, resource="chw_mother_view",
                             purpose="care", occurred_at=timezone.now())
    contact = m.contacts.filter(active=True, is_primary=True).first()
    now = timezone.now()
    return _render(
        request, template="web/chw_mother.html", m=m, asg=asg, contact=contact,
        next_clinic_visit=m.appointments.filter(status__in=["scheduled", "confirmed"], scheduled_for__gte=now).order_by("scheduled_for").first(),
        visits=asg.visits.order_by("-occurred_at")[:6], outcomes=CommunityVisit.Outcome.choices,
        visit_uuid=uuid.uuid4(), concern_uuid=uuid.uuid4())


@workspace_required("chw")
def visits(request):
    qs = CommunityVisit.objects.filter(assignment__chw=request.user).select_related("assignment__mother").order_by("-occurred_at")
    page, qstr = _page(request, qs)
    return _render(request, template="web/chw_visits.html", page=page, qstr=qstr)


@workspace_required("chw")
def tasks(request):
    if request.method == "POST":
        task_post(request)
        return redirect(request.POST.get("back") or "web:chw_tasks")
    now = timezone.now()
    show = "done" if request.GET.get("show") == "done" else "open"
    statuses = FollowUpTask.OPEN_STATUSES if show == "open" else ("completed", "unable", "cancelled")
    qs = (FollowUpTask.objects.filter(assigned_user=request.user, status__in=statuses).select_related("mother", "assigned_user")
          .order_by("due_at" if show == "open" else "-due_at"))
    page, qstr = _page(request, qs)
    from apps.followups import services as svc
    labels = dict(FollowUpTask.Status.choices)
    for t in page:
        t.mother_url = reverse("web:chw_mother", args=[t.mother_id])
        t.overdue = t.status in FollowUpTask.OPEN_STATUSES and t.due_at < now
        t.next = [(s.value, labels[s.value]) for s in svc.TRANSITIONS[svc.S(t.status)]]
    return _render(request, template="web/clinician_followups.html", page=page, qstr=qstr, show=show)
