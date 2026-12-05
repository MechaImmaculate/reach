"""Referral board, creating a referral from a concern, and the facility map.
Distances are straight-line ESTIMATES from PostGIS and are always labelled as such."""
from django.contrib import messages
from django.contrib.gis.db.models.functions import Distance
from django.core.exceptions import PermissionDenied
from django.db.models import F, Prefetch
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone

from apps.consent.services import ConsentRequired
from apps.facilities.models import Facility, FacilityService, Service
from apps.referrals import services as ref_svc
from apps.referrals.models import Referral
from apps.triage import services as triage_svc
from apps.triage.models import Concern

from .access import workspace_required
from .clinician_views import _page
from .views import _render

OPEN = ["issued", "sent", "acknowledged", "arrived", "under_assessment", "unresolved"]
DONE = ["completed", "cancelled", "declined"]
LABELS = {
    "sent": "Mark as sent to the receiving facility", "acknowledged": "Receiving facility has acknowledged it",
    "declined": "Receiving facility declines it", "arrived": "The mother has arrived",
    "under_assessment": "She is under assessment", "completed": "Complete, with the outcome",
    "cancelled": "Cancel this referral", "unresolved": "Mark unresolved (we cannot confirm what happened)"}


def _board(request):
    fac, user = request.active_facility, request.user
    direction = "in" if request.GET.get("dir") == "in" else "out"
    show = "done" if request.GET.get("show") == "done" else "open"
    if request.method == "POST":
        try:
            ref_svc.act(request.POST.get("referral", ""), request.POST.get("to", ""), user,
                        note=request.POST.get("note", ""), outcome=request.POST.get("outcome", ""))
            messages.success(request, "Referral updated.")
        except PermissionDenied as e:
            messages.error(request, str(e) or "You cannot make that change.")
        except ref_svc.IllegalTransition:
            messages.error(request, "That change is not allowed from the referral's current status.")
        except ValueError as e:
            messages.error(request, str(e))
        except Referral.DoesNotExist:
            messages.error(request, "We could not find that referral.")
        return redirect(request.POST.get("back") or request.path)
    field = "to_facility" if direction == "in" else "from_facility"
    qs = (Referral.objects.filter(**{field: fac}, status__in=OPEN if show == "open" else DONE)
          .select_related("mother", "from_facility", "to_facility", "required_service", "referring_provider")
          .prefetch_related("events__actor").order_by("-issued_at", "-created_at"))
    page, qstr = _page(request, qs)
    for r in page:
        r.actions = [(s.value, LABELS[s.value]) for s in ref_svc.next_actions(user, r)]
        r.timeline = sorted(r.events.all(), key=lambda e: e.occurred_at)
    counts = {"out": Referral.objects.filter(from_facility=fac, status__in=OPEN).count(),
              "in": Referral.objects.filter(to_facility=fac, status__in=OPEN).count()}
    return _render(request, template="web/referral_board.html", page=page, qstr=qstr, direction=direction, show=show, counts=counts)


@workspace_required("clinician")
def clinician_referrals(request):
    return _board(request)


@workspace_required("facility")
def facility_referrals(request):
    return _board(request)


@workspace_required("clinician")
def refer(request, pk):
    c = get_object_or_404(Concern.objects.select_related("mother", "assigned_facility"), pk=pk, assigned_facility=request.active_facility)
    origin = c.assigned_facility
    services = list(Service.objects.order_by("category", "name"))
    by_id = {str(s.pk): s for s in services}
    service = by_id.get(request.GET.get("service") or request.POST.get("service"))
    dests = []
    if service:
        qs = (FacilityService.objects.filter(service=service, facility__status="active", facility__accepts_referrals=True)
              .exclude(facility=origin).select_related("facility"))
        if origin.location:
            qs = qs.annotate(distance=Distance("facility__location", origin.location)).order_by(F("distance").asc(nulls_last=True))
        now = timezone.now()
        for fs in qs:
            d = getattr(fs, "distance", None)
            fs.km = round(d.km, 1) if d is not None else None
            fs.age_days = (now - fs.last_verified_at).days if fs.last_verified_at else None
            fs.verified_ok = fs.status in ("available", "limited") and fs.last_verified_at is not None
            dests.append(fs)
    if request.method == "POST" and service:
        dest = next((fs.facility for fs in dests if str(fs.facility_id) == request.POST.get("destination")), None)
        try:
            if dest is None:
                raise ValueError("Choose a destination facility.")
            ref = ref_svc.create_and_issue(c, request.user, dest, service, request.POST.get("priority", ""),
                                           request.POST.get("clinical_reason", ""), request.POST.get("override_reason", ""))
            messages.success(request, f"Referral {ref.short_code} issued to {dest.name}. Tell the receiving facility and mark it sent once you have.")
            return redirect("web:clinician_referrals")
        except PermissionDenied as e:
            messages.error(request, str(e) or "You are not allowed to refer for this concern.")
        except ConsentRequired:
            messages.error(request, "She has not agreed to share her information with another facility. Recording consent is not built into Reach yet, "
                                    "so record it first. Emergency referrals do not need this.")
        except (ref_svc.IllegalTransition, triage_svc.IllegalTransition):
            messages.error(request, "This concern's current status does not allow a referral.")
        except ValueError as e:
            messages.error(request, str(e))
    return _render(request, template="web/clinician_refer.html", c=c, services=services, service=service, dests=dests,
                   priorities=Referral.Priority.choices, has_location=bool(origin.location))


@workspace_required("clinician")
def facility_map(request):
    fac, now = request.active_facility, timezone.now()
    qs = (Facility.objects.filter(status="active", location__isnull=False)
          .prefetch_related(Prefetch("services", FacilityService.objects.select_related("service"))))
    if fac and fac.location:
        qs = qs.annotate(distance=Distance("location", fac.location)).order_by("distance")
    rows = []
    for f in qs:
        d = getattr(f, "distance", None)
        svcs = [{"code": s.service.code, "name": s.service.name, "status": s.status,
                 "days": (now - s.last_verified_at).days if s.last_verified_at else None} for s in f.services.all()]
        rows.append({"id": str(f.pk), "name": f.name, "type": f.get_facility_type_display(), "level": f.kephl_level,
                     "lat": f.location.y, "lng": f.location.x, "km": round(d.km, 1) if d is not None else None,
                     "accepts": f.accepts_referrals, "origin": bool(fac and f.pk == fac.pk), "services": svcs,
                     "synthetic": f.is_synthetic})
    return _render(request, template="web/clinician_map.html", rows=rows, services=Service.objects.order_by("name"))
