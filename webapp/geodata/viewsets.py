"""Viewsets in the style of Lab 5: Django REST Framework + its GIS extension.

Each viewset answers with GeoJSON (GeoFeatureModelSerializer) when asked for
?format=geojson, and with plain attributes otherwise. Filters:
  ?in_bbox=west,south,east,north     InBBoxFilter, keeps features that overlap the box
  ?dist=metres&point=lon,lat         DistanceToPointFilter (change patches)
  ?from_class=crop&to_class=built    django-filter on ordinary fields
"""
from django.shortcuts import get_object_or_404
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import viewsets
from rest_framework.permissions import AllowAny
from rest_framework_gis.filters import DistanceToPointFilter, InBBoxFilter

from accounts.models import WorkZone

from .api import ActorMixin, HasPerm, wants_geojson
from .models import ChangePatch, HotspotCell, ValidationBlock
from .pagination import LimitPagination
from .serializers import (
    ChangePatchGeoSerializer,
    ChangePatchSerializer,
    HotspotGeoSerializer,
    HotspotSerializer,
    ValidationBlockGeoSerializer,
    ValidationBlockSerializer,
    ZoneGeoSerializer,
    ZoneSerializer,
)


class TwoRepresentations:
    geo_serializer_class = None
    plain_serializer_class = None

    def get_serializer_class(self):
        return self.geo_serializer_class if wants_geojson(self.request) else self.plain_serializer_class


class GeoReadOnlyViewSet(ActorMixin, TwoRepresentations, viewsets.ReadOnlyModelViewSet):
    pagination_class = LimitPagination
    filter_backends = [InBBoxFilter, DjangoFilterBackend]
    bbox_filter_field = "geom"
    bbox_filter_include_overlapping = True


class HotspotViewSet(GeoReadOnlyViewSet):
    """Aggregated 1 km cells: the precision the public gets."""

    queryset = HotspotCell.objects.all()
    permission_classes = [AllowAny]
    geo_serializer_class = HotspotGeoSerializer
    plain_serializer_class = HotspotSerializer


class ChangePatchViewSet(GeoReadOnlyViewSet):
    queryset = ChangePatch.objects.order_by("-area_m2", "id")
    permission_classes = [HasPerm.of("geodata.view_results")]
    geo_serializer_class = ChangePatchGeoSerializer
    plain_serializer_class = ChangePatchSerializer
    filter_backends = [InBBoxFilter, DistanceToPointFilter, DjangoFilterBackend]
    distance_filter_field = "geom"
    distance_filter_convert_meters = True
    filterset_fields = {"from_class": ["exact"], "to_class": ["exact"], "area_m2": ["gte"]}


class ZonePatchViewSet(ChangePatchViewSet):
    """/zones/<id>/change-patches/ : patches that intersect one zone."""

    def get_queryset(self):
        zone = get_object_or_404(WorkZone, pk=self.kwargs["zone_pk"])
        return super().get_queryset().filter(geom__intersects=zone.geom)


class ZoneViewSet(GeoReadOnlyViewSet):
    queryset = WorkZone.objects.all()
    permission_classes = [HasPerm.of("geodata.view_results")]
    geo_serializer_class = ZoneGeoSerializer
    plain_serializer_class = ZoneSerializer


class ValidationBlockViewSet(GeoReadOnlyViewSet):
    """The spatial cross-validation blocks, with the model's score in each."""

    queryset = ValidationBlock.objects.all()
    permission_classes = [HasPerm.of("geodata.view_results")]
    geo_serializer_class = ValidationBlockGeoSerializer
    plain_serializer_class = ValidationBlockSerializer
    filterset_fields = ["fold"]
