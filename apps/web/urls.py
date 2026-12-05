from django.contrib.auth.views import LogoutView
from django.urls import path

from . import chw_views as chw
from . import clinician_views as cv
from . import referral_views as rv
from . import mother_views, views

app_name = "web"
urlpatterns = [
    path("", views.home, name="home"),
    path("accounts/login/", views.ReachLoginView.as_view(), name="login"),
    path("accounts/logout/", LogoutView.as_view(next_page="web:home"), name="logout"),  # POST only
    path("app/", views.landing, name="landing"),
    path("app/switch-facility/", views.switch_facility, name="switch_facility"),
    path("app/clinician/", views.clinician, name="clinician"),
    path("app/clinician/queue/", cv.queue, name="clinician_queue"),
    path("app/clinician/queue/<uuid:pk>/", cv.concern, name="clinician_concern"),
    path("app/clinician/mothers/", cv.mothers, name="clinician_mothers"),
    path("app/clinician/mothers/<uuid:pk>/", cv.mother, name="clinician_mother"),
    path("app/clinician/followups/", cv.followups, name="clinician_followups"),
    path("app/clinician/consultations/", cv.consultations, name="clinician_consultations"),
    path("app/clinician/queue/<uuid:pk>/refer/", rv.refer, name="clinician_refer"),
    path("app/clinician/referrals/", rv.clinician_referrals, name="clinician_referrals"),
    path("app/clinician/map/", rv.facility_map, name="clinician_map"),
    path("app/facility/referrals/", rv.facility_referrals, name="facility_referrals"),
    path("app/clinician/schedule/", views.clinician_schedule, name="clinician_schedule"),
    path("app/chw/", chw.overview, name="chw"),
    path("app/chw/mothers/", chw.mothers, name="chw_mothers"),
    path("app/chw/mothers/<uuid:pk>/", chw.mother, name="chw_mother"),
    path("app/chw/visits/", chw.visits, name="chw_visits"),
    path("app/chw/tasks/", chw.tasks, name="chw_tasks"),
    path("app/facility/", views.facility, name="facility"),
    path("app/county/", views.county, name="county"),
    path("app/system/", views.system, name="system"),
    path("mother/", mother_views.dashboard, name="mother_home"),
    path("mother/signin/", mother_views.signin, name="mother_signin"),
    path("mother/verify/", mother_views.verify, name="mother_verify"),
    path("mother/messages/", mother_views.messages_page, name="mother_messages"),
    path("mother/book/", mother_views.book, name="mother_book"),
    path("mother/cancel/", mother_views.cancel, name="mother_cancel"),
    path("mother/signout/", mother_views.signout, name="mother_signout"),
]
