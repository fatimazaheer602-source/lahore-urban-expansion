from django.urls import path

from . import api, viewsets

app_name = "api"

LIST = {"get": "list"}
DETAIL = {"get": "retrieve"}

# Resource-oriented URIs: the path names the thing, the HTTP method names the operation.
urlpatterns = [
    path("", api.CatalogueView.as_view(), name="catalogue"),
    path("hotspots/", viewsets.HotspotViewSet.as_view(LIST), name="hotspots"),
    path("change-patches/", viewsets.ChangePatchViewSet.as_view(LIST), name="patches"),
    path("change-patches/<int:pk>/", viewsets.ChangePatchViewSet.as_view(DETAIL), name="patch"),
    path("transitions/", api.TransitionsView.as_view(), name="transitions"),
    path("admin-units/", api.AdminUnitsView.as_view(), name="admin-units"),
    path("validation-blocks/", viewsets.ValidationBlockViewSet.as_view(LIST), name="validation-blocks"),
    path("zones/", viewsets.ZoneViewSet.as_view(LIST), name="zones"),
    path("zones/stats/", api.ZoneStatsView.as_view(), name="zones-stats"),
    path("zones/<int:pk>/stats/", api.ZoneStatsView.as_view(), name="zone-stats"),
    path("zones/<int:zone_pk>/change-patches/", viewsets.ZonePatchViewSet.as_view(LIST), name="zone-patches"),
    path("reference-points/", api.ReferencePointListView.as_view(), name="points"),
    path("reference-points/<int:pk>/", api.ReferencePointDetailView.as_view(), name="point"),
    path("reference-points/<int:pk>/interpretations/", api.PointInterpretationsView.as_view(), name="point-labels"),
    path("interpretations/<int:pk>/", api.InterpretationDetailView.as_view(), name="label"),
    path("processes/", api.ProcessListView.as_view(), name="processes"),
    path("processes/<slug:process_id>/", api.ProcessDescribeView.as_view(), name="process"),
    path("processes/<slug:process_id>/execution/", api.ProcessExecuteView.as_view(), name="process-execute"),
    path("study-area/", api.StudyAreaView.as_view(), name="study-area"),
    path("pixel/", api.PixelView.as_view(), name="pixel"),
    path("auth/token/", api.TokenView.as_view(), name="token"),
    path("auth/token/revoke/", api.TokenRevokeView.as_view(), name="token-revoke"),
    path("audit/", api.AuditListView.as_view(), name="audit"),
]
