"""Serializers: how a row becomes data on the wire (Lab 5).

Each resource has two representations:
  GeoFeatureModelSerializer -> GeoJSON features (?format=geojson, or Accept: application/geo+json)
  plain serializer          -> attributes only, with a centroid (?format=json, the default)
"""
from rest_framework import serializers
from rest_framework_gis.fields import GeometryField
from rest_framework_gis.serializers import GeoFeatureModelSerializer

from accounts.models import WorkZone

from .models import ChangePatch, HotspotCell, ValidationBlock


class _PatchFields(serializers.Serializer):
    area_ha = serializers.SerializerMethodField()

    def get_area_ha(self, patch):
        return round(patch.area_m2 / 10_000, 3) if patch.area_m2 is not None else None


class ChangePatchGeoSerializer(_PatchFields, GeoFeatureModelSerializer):
    geom = GeometryField(precision=6)  # 6 decimals is about 0.1 m: enough, and a smaller response

    class Meta:
        model = ChangePatch
        geo_field = "geom"
        fields = ["id", "from_class", "to_class", "epoch_from", "epoch_to", "area_ha", "mean_confidence"]


class ChangePatchSerializer(_PatchFields, serializers.ModelSerializer):
    centroid = serializers.SerializerMethodField()

    class Meta:
        model = ChangePatch
        fields = ["id", "from_class", "to_class", "epoch_from", "epoch_to", "area_ha", "mean_confidence", "centroid"]

    def get_centroid(self, patch):
        c = patch.geom.centroid
        return [round(c.x, 6), round(c.y, 6)]


class _HotspotFields(serializers.Serializer):
    share = serializers.SerializerMethodField()
    converted_ha = serializers.SerializerMethodField()

    def get_share(self, cell):
        return round(cell.share, 4)

    def get_converted_ha(self, cell):
        return round(cell.converted_m2 / 10_000, 2)


class HotspotGeoSerializer(_HotspotFields, GeoFeatureModelSerializer):
    geom = GeometryField(precision=5)

    class Meta:
        model = HotspotCell
        geo_field = "geom"
        fields = ["id", "share", "converted_ha"]


class HotspotSerializer(_HotspotFields, serializers.ModelSerializer):
    class Meta:
        model = HotspotCell
        fields = ["id", "share", "converted_ha"]


class ZoneGeoSerializer(GeoFeatureModelSerializer):
    geom = GeometryField(precision=5)

    class Meta:
        model = WorkZone
        geo_field = "geom"
        fields = ["id", "name"]


class ZoneSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkZone
        fields = ["id", "name"]


class ValidationBlockGeoSerializer(GeoFeatureModelSerializer):
    geom = GeometryField(precision=5)

    class Meta:
        model = ValidationBlock
        geo_field = "geom"
        fields = ["id", "block_id", "fold", "n_test", "accuracy", "macro_f1"]


class ValidationBlockSerializer(serializers.ModelSerializer):
    class Meta:
        model = ValidationBlock
        fields = ["id", "block_id", "fold", "n_test", "accuracy", "macro_f1"]
