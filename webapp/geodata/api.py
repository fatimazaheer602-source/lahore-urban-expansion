"""REST API (web services lecture).

Resources are nouns with predictable URIs; HTTP methods carry the operation;
one resource has several representations (JSON attributes, GeoJSON features, HTML).
Every request repeats what it needs (filters, format, credentials): the server keeps
no per-client state between requests apart from the session cookie.
"""
import json
from pathlib import Path

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.gis.gdal import GDALRaster
from django.contrib.gis.geos import GEOSException, GEOSGeometry, Point, Polygon
from django.shortcuts import get_object_or_404
from django.urls import reverse
from rest_framework import serializers, status
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, BasePermission
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from accounts import mfa
from accounts.actor import set_actor
from accounts.models import WorkZone
from accounts.roles import role_of
from accounts.tokens import issue_token, revoke_tokens
from audit.log import record
from audit.models import AuditEvent

from . import policies, spatial
from .models import LAND_CLASSES, Interpretation, ReferencePoint

CLASS_CODES = [c for c, _ in LAND_CLASSES]
MAX_FEATURES = 5000
MAX_PROCESS_AREA_KM2 = 1500


# ---------------------------------------------------------------- helpers


class ActorMixin:
    """Re-tell PostgreSQL who the caller is once DRF has authenticated a token."""

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        set_actor(request.user)


class HasPerm(BasePermission):
    """Usage: permission_classes = [HasPerm.of('geodata.view_results')]."""

    perm = None

    @classmethod
    def of(cls, perm):
        return type(f"HasPerm_{perm}", (cls,), {"perm": perm})

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.has_perm(self.perm))


def wants_geojson(request) -> bool:
    return request.accepted_renderer.format in ("geojson", "api")


def parse_bbox_values(request):
    """?in_bbox=west,south,east,north in EPSG:4326, the same parameter as Lab 5's InBBoxFilter."""
    raw = request.query_params.get("in_bbox")
    if not raw:
        return None
    try:
        west, south, east, north = (float(v) for v in raw.split(","))
    except ValueError:
        raise ValidationError({"in_bbox": "Use in_bbox=west,south,east,north in EPSG:4326."})
    if not (west < east and south < north):
        raise ValidationError({"in_bbox": "West must be less than east, and south less than north."})
    return west, south, east, north


def parse_bbox(request):
    values = parse_bbox_values(request)
    if values is None:
        return None
    poly = Polygon.from_bbox(values)
    poly.srid = 4326
    return poly


def limit_of(request) -> int:
    try:
        return max(1, min(int(request.query_params.get("limit", 1000)), MAX_FEATURES))
    except ValueError:
        raise ValidationError({"limit": "Must be a whole number."})


def feature_collection(features, matched):
    return {
        "type": "FeatureCollection",
        "numberMatched": matched,
        "numberReturned": len(features),
        "features": features,
    }


# ---------------------------------------------------------------- registry


class CatalogueView(APIView):
    """The registry role: tells a consumer which services exist and where."""

    permission_classes = [AllowAny]

    def get(self, request):
        base = request.build_absolute_uri("/").rstrip("/")
        ws = settings.GEOSERVER_WORKSPACE
        return Response(
            {
                "title": "Lahore land-cover change services",
                "rest_resources": {
                    "hotspots": base + reverse("api:hotspots"),
                    "change_patches": base + reverse("api:patches"),
                    "zones": base + reverse("api:zones"),
                    "admin_units": base + reverse("api:admin-units"),
                    "transitions": base + reverse("api:transitions"),
                    "validation_blocks": base + reverse("api:validation-blocks"),
                    "reference_points": base + reverse("api:points"),
                    "processes": base + reverse("api:processes"),
                    "pixel": base + reverse("api:pixel") + "?lat=31.52&lon=74.35",
                    "token": base + reverse("api:token"),
                },
                "ogc_services": {
                    "wms_capabilities": base + reverse("ogc", args=["wms"]) + "?service=WMS&request=GetCapabilities",
                    "wfs_capabilities": base + reverse("ogc", args=["wfs"]) + "?service=WFS&request=GetCapabilities",
                    "layers": settings.OGC_LAYER_ACCESS,
                    "note": f"Layers are published by GeoServer (workspace '{ws}') and reached through this site's gateway.",
                },
                "representations": ["application/json", "application/geo+json (?format=geojson)", "text/html (browser)"],
                "authentication": ["session cookie (browser)", "Authorization: Bearer <signed token> (programs)"],
            }
        )


class ZoneStatsView(ActorMixin, APIView):
    """/zones/<id>/stats/ : a spatial join computed in PostGIS."""

    permission_classes = [HasPerm.of("geodata.view_results")]

    def get(self, request, pk=None):
        if pk is not None:
            get_object_or_404(WorkZone, pk=pk)
        return Response(spatial.zone_stats(pk))


# ---------------------------------------------------------------- reference points and labels


def point_payload(user, point, exact: bool):
    if exact:
        lon, lat = round(point.geom.x, 6), round(point.geom.y, 6)
    else:
        lon, lat = policies.coarsen(point.geom)
    data = {"id": point.pk, "sample_id": point.sample_id, "lon": lon, "lat": lat, "stratum": point.stratum, "resolved": point.is_resolved}
    if user.has_perm("geodata.label_points"):
        data["labelled_by_me"] = sorted(
            Interpretation.objects.filter(point=point, interpreter=user).values_list("year", flat=True)
        )
    if user.has_perm("geodata.label_points") and policies.can_see_map_class(user, point):
        data.update(map_class_2020=point.map_class_2020, map_class_2024=point.map_class_2024)
    if point.is_resolved:
        # Once a reviewer has resolved a point, blind labelling no longer applies, so the map's class is shown beside the final one.
        data.update(
            final_class_2020=point.final_class_2020,
            final_class_2024=point.final_class_2024,
            map_class_2020=point.map_class_2020,
            map_class_2024=point.map_class_2024,
        )
    return data


class PointInput(serializers.Serializer):
    sample_id = serializers.CharField(max_length=32)
    lon = serializers.FloatField(min_value=-180, max_value=180)
    lat = serializers.FloatField(min_value=-90, max_value=90)
    stratum = serializers.CharField(max_length=40)
    map_class_2020 = serializers.ChoiceField(choices=CLASS_CODES, required=False, allow_blank=True)
    map_class_2024 = serializers.ChoiceField(choices=CLASS_CODES, required=False, allow_blank=True)
    reason = serializers.CharField(required=False, allow_blank=True)


class ReferencePointListView(ActorMixin, APIView):
    permission_classes = [HasPerm.of("geodata.view_referencepoint")]

    def get(self, request):
        user = request.user
        exact = policies.point_precision_for(user) is None
        qs = policies.points_visible_to(user)
        bbox = parse_bbox(request)
        if bbox is not None:
            qs = qs.filter(geom__intersects=bbox)
        rows = [point_payload(user, p, exact) for p in qs[: limit_of(request)]]
        if wants_geojson(request):
            return Response(
                feature_collection(
                    [
                        {"type": "Feature", "id": r["id"], "geometry": {"type": "Point", "coordinates": [r["lon"], r["lat"]]}, "properties": r}
                        for r in rows
                    ],
                    qs.count(),
                )
            )
        return Response(rows)

    def post(self, request):
        if not request.user.has_perm("geodata.add_referencepoint"):
            raise PermissionDenied("Only reviewers can add reference points.")
        data = PointInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        point = ReferencePoint.objects.create(
            sample_id=v["sample_id"],
            geom=Point(v["lon"], v["lat"], srid=4326),
            stratum=v["stratum"],
            map_class_2020=v.get("map_class_2020", ""),
            map_class_2024=v.get("map_class_2024", ""),
            created_by=request.user,
        )
        record("point.create", request=request, target=point, after={"sample_id": point.sample_id, "stratum": point.stratum}, geom_after=point.geom, reason=v.get("reason", ""))
        return Response(point_payload(request.user, point, exact=True), status=status.HTTP_201_CREATED)


class ReferencePointDetailView(ActorMixin, APIView):
    permission_classes = [HasPerm.of("geodata.view_referencepoint")]

    def get_point(self, request, pk):
        point = policies.points_visible_to(request.user).filter(pk=pk).first()
        if point is None:
            raise NotFound()  # not visible: do not reveal whether it exists
        return point

    def get(self, request, pk):
        point = self.get_point(request, pk)
        return Response(point_payload(request.user, point, policies.point_precision_for(request.user) is None))

    def put(self, request, pk):
        point = self.get_point(request, pk)
        if not request.user.has_perm("geodata.change_referencepoint"):
            raise PermissionDenied("Only reviewers can change reference points.")
        data = PointInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        if not v.get("reason"):
            raise ValidationError({"reason": "Say why the point is changing; it is kept in the audit log."})
        before = {"sample_id": point.sample_id, "stratum": point.stratum, "map_class_2020": point.map_class_2020, "map_class_2024": point.map_class_2024}
        geom_before = point.geom.clone()
        point.sample_id, point.stratum = v["sample_id"], v["stratum"]
        point.geom = Point(v["lon"], v["lat"], srid=4326)
        point.map_class_2020 = v.get("map_class_2020", point.map_class_2020)
        point.map_class_2024 = v.get("map_class_2024", point.map_class_2024)
        point.save()
        after = {"sample_id": point.sample_id, "stratum": point.stratum, "map_class_2020": point.map_class_2020, "map_class_2024": point.map_class_2024}
        record("point.update", request=request, target=point, before=before, after=after, geom_before=geom_before, geom_after=point.geom, reason=v["reason"])
        return Response(point_payload(request.user, point, exact=True))

    def delete(self, request, pk):
        point = self.get_point(request, pk)
        if not request.user.has_perm("geodata.delete_referencepoint"):
            raise PermissionDenied("Only reviewers can delete reference points.")
        reason = request.query_params.get("reason") or request.data.get("reason", "")
        if not reason:
            raise ValidationError({"reason": "Say why the point is being deleted."})
        record("point.delete", request=request, target=point, before={"sample_id": point.sample_id}, geom_before=point.geom, reason=reason)
        point.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class InterpretationInput(serializers.Serializer):
    year = serializers.ChoiceField(choices=[2020, 2024])
    reference_class = serializers.ChoiceField(choices=CLASS_CODES)
    imagery_source = serializers.ChoiceField(choices=[c for c, _ in Interpretation.IMAGERY_SOURCES])
    imagery_date = serializers.DateField(required=False, allow_null=True)
    confidence = serializers.ChoiceField(choices=["high", "medium", "low"], default="medium")
    comment = serializers.CharField(required=False, allow_blank=True)
    reason = serializers.CharField(required=False, allow_blank=True)


class PointInterpretationsView(ActorMixin, APIView):
    """/reference-points/<id>/interpretations/"""

    permission_classes = [HasPerm.of("geodata.view_interpretation")]

    def get(self, request, pk):
        point = policies.points_visible_to(request.user).filter(pk=pk).first()
        if point is None:
            raise NotFound()
        return Response([i.as_dict() for i in policies.interpretations_visible_to(request.user, point)])

    def post(self, request, pk):
        point = ReferencePoint.objects.filter(pk=pk).first()
        if point is None:
            raise NotFound()
        allowed, why = policies.can_label(request.user, point)
        if not allowed:
            if not policies.points_visible_to(request.user).filter(pk=pk).exists():
                raise NotFound()
            raise PermissionDenied(why)
        data = InterpretationInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        if Interpretation.objects.filter(point=point, interpreter=request.user, year=v["year"]).exists():
            raise ValidationError({"year": "You already labelled this point for this year. Edit that label instead."})
        interp = Interpretation.objects.create(
            point=point,
            interpreter=request.user,
            year=v["year"],
            reference_class=v["reference_class"],
            imagery_source=v["imagery_source"],
            imagery_date=v.get("imagery_date"),
            confidence=v["confidence"],
            comment=v.get("comment", ""),
        )
        record("label.create", request=request, target=interp, after=interp.as_dict())
        return Response(interp.as_dict(), status=status.HTTP_201_CREATED)


class InterpretationDetailView(ActorMixin, APIView):
    """/interpretations/<id>/ : the classic place for broken access control.

    Changing the number in the URL must never reach someone else's record unless
    the role allows it, so the check runs on every request, for this object.
    """

    permission_classes = [HasPerm.of("geodata.view_interpretation")]

    def get_object(self, request, pk):
        interp = Interpretation.objects.select_related("point", "interpreter").filter(pk=pk).first()
        if interp is None or not policies.can_view_interpretation(request.user, interp):
            raise NotFound()
        return interp

    def get(self, request, pk):
        return Response(self.get_object(request, pk).as_dict())

    def put(self, request, pk):
        interp = self.get_object(request, pk)
        allowed, reason_required = policies.can_change_interpretation(request.user, interp)
        if not allowed:
            raise PermissionDenied("You can only change your own labels, and only before the point is resolved.")
        data = InterpretationInput(data=request.data)
        data.is_valid(raise_exception=True)
        v = data.validated_data
        if reason_required and not v.get("reason"):
            raise ValidationError({"reason": "You are changing someone else's label. Say why."})
        if v["year"] != interp.year:
            raise ValidationError({"year": "The year of a label cannot change. Delete it and add a new one."})
        before = interp.as_dict()
        for field in ("reference_class", "imagery_source", "imagery_date", "confidence", "comment"):
            if field in v:
                setattr(interp, field, v[field])
        interp.save()
        record("label.update", request=request, target=interp, before=before, after=interp.as_dict(), reason=v.get("reason", ""))
        return Response(interp.as_dict())

    def delete(self, request, pk):
        interp = self.get_object(request, pk)
        allowed, reason_required = policies.can_change_interpretation(request.user, interp)
        if not allowed:
            raise PermissionDenied("You can only delete your own labels, and only before the point is resolved.")
        reason = request.query_params.get("reason") or request.data.get("reason", "")
        if reason_required and not reason:
            raise ValidationError({"reason": "You are deleting someone else's label. Say why."})
        record("label.delete", request=request, target=interp, before=interp.as_dict(), reason=reason)
        interp.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------- aggregates for the dashboards


class TransitionsView(ActorMixin, APIView):
    """/transitions/ : area of each from -> to class change, optionally inside ?in_bbox."""

    permission_classes = [HasPerm.of("geodata.view_results")]

    def get(self, request):
        rows = spatial.transitions(parse_bbox_values(request))
        return Response([{**r, "km2": round(r["km2"], 4)} for r in rows])


class AdminUnitsView(ActorMixin, APIView):
    """/admin-units/ : change summarised by administrative unit. Public, because it is aggregated.

    ?format=geojson          polygons with unit area, changed area and the change rate
    ?format=geojson&points=1 one point per unit (ST_PointOnSurface), for proportional symbols
    ?from_class=&to_class=   which change to summarise (default cropland -> built-up)
    """

    permission_classes = [AllowAny]

    def get(self, request):
        frm = request.query_params.get("from_class", "crop")
        to = request.query_params.get("to_class", "built")
        if frm not in CLASS_CODES or to not in CLASS_CODES:
            raise ValidationError({"detail": f"from_class and to_class must be in {CLASS_CODES}."})
        rows = spatial.admin_unit_stats(frm, to, parse_bbox_values(request))
        props = [
            {
                "id": r["id"],
                "name": r["name"],
                "level": r["level"],
                "is_demo": r["is_demo"],
                "unit_km2": round(r["unit_m2"] / 1e6, 3),
                "changed_ha": round(r["changed_m2"] / 1e4, 2),
                "changed_rate": round(r["changed_m2"] / r["unit_m2"], 5) if r["unit_m2"] else 0,
                "patches": r["patches"],
            }
            for r in rows
        ]
        if not wants_geojson(request):
            return Response(props)
        key = "point" if request.query_params.get("points") else "geom"
        features = [
            {"type": "Feature", "id": pr["id"], "geometry": json.loads(r[key]), "properties": pr} for r, pr in zip(rows, props)
        ]
        return Response(feature_collection(features, len(features)))


# ---------------------------------------------------------------- processes (the WPS idea, OGC API - Processes style)

PROCESSES = {
    "change-area": {
        "id": "change-area",
        "title": "Land-cover change inside an area",
        "description": "Area of each class transition (2020 to 2024) inside a polygon, computed in PostGIS in UTM 43N.",
        "inputs": {
            "geometry": {"description": f"GeoJSON Polygon or MultiPolygon in EPSG:4326, up to {MAX_PROCESS_AREA_KM2} km²", "required": True}
        },
        "outputs": {"transitions": "List of {from_class, to_class, patches, km2}", "total_changed_km2": "number"},
    }
}


class ProcessListView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        return Response(
            {
                "processes": [
                    {"id": p["id"], "title": p["title"], "describe": reverse("api:process", args=[p["id"]])} for p in PROCESSES.values()
                ]
            }
        )


class ProcessDescribeView(APIView):
    """DescribeProcess: what the analysis needs and what it returns."""

    permission_classes = [AllowAny]

    def get(self, request, process_id):
        if process_id not in PROCESSES:
            raise NotFound()
        return Response({**PROCESSES[process_id], "execute": reverse("api:process-execute", args=[process_id])})


class ProcessExecuteView(ActorMixin, APIView):
    """Execute: the client sends inputs, the server does the heavy work, the result comes back."""

    permission_classes = [HasPerm.of("geodata.run_process")]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "process"

    def post(self, request, process_id):
        if process_id not in PROCESSES:
            raise NotFound()
        raw = request.data.get("geometry")
        if not raw:
            raise ValidationError({"geometry": "Required."})
        try:
            geom = GEOSGeometry(json.dumps(raw) if isinstance(raw, dict) else str(raw), srid=4326)
        except (GEOSException, ValueError, TypeError):
            raise ValidationError({"geometry": "Not valid GeoJSON."})
        if geom.geom_type not in ("Polygon", "MultiPolygon"):
            raise ValidationError({"geometry": "Must be a Polygon or MultiPolygon."})
        if not geom.valid:
            raise ValidationError({"geometry": f"Invalid geometry: {geom.valid_reason}"})
        area_km2 = geom.transform(settings.METRIC_SRID, clone=True).area / 1e6
        if area_km2 > MAX_PROCESS_AREA_KM2:
            raise ValidationError({"geometry": f"Area {area_km2:.0f} km² exceeds the {MAX_PROCESS_AREA_KM2} km² limit."})
        rows = spatial.change_area_in_polygon(geom.json)
        result = {
            "process": process_id,
            "inputs": {"area_km2": round(area_km2, 3)},
            "outputs": {
                "transitions": [{**r, "km2": round(r["km2"], 4)} for r in rows],
                "total_changed_km2": round(sum(r["km2"] for r in rows), 4),
            },
        }
        record("process.execute", request=request, after={"process": process_id, "area_km2": round(area_km2, 3)}, geom_after=geom)
        return Response(result)


# ---------------------------------------------------------------- pixel query (reads the pipeline's COGs)

CLASS_ORDER = ["built", "crop", "veg", "bare", "water"]  # raster class value = index + 1, probability band = index + 1


def sample_raster(path: Path, lon: float, lat: float):
    if not path.exists():
        return None
    raster = GDALRaster(str(path))
    pt = Point(lon, lat, srid=4326)
    pt.transform(raster.srid)
    ox, oy = raster.origin.x, raster.origin.y
    sx, sy = raster.scale.x, raster.scale.y
    col, row = int((pt.x - ox) / sx), int((pt.y - oy) / sy)
    if not (0 <= col < raster.width and 0 <= row < raster.height):
        return []
    values = []
    for band in raster.bands:
        cell = band.data(offset=(col, row), size=(1, 1))
        values.append(int(cell.flatten()[0]) if hasattr(cell, "flatten") else int(list(cell)[0]))
    return values


class PixelView(ActorMixin, APIView):
    permission_classes = [HasPerm.of("geodata.view_results")]

    def get(self, request):
        try:
            lat, lon = float(request.query_params["lat"]), float(request.query_params["lon"])
        except (KeyError, ValueError):
            raise ValidationError({"detail": "lat and lon are required numbers."})
        out = {"lat": lat, "lon": lon}
        for year in (2020, 2024):
            probs = sample_raster(settings.RESULTS_DIR / f"prob_{year}.tif", lon, lat)
            if probs is None:
                return Response({"detail": f"prob_{year}.tif is not loaded yet."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
            if not probs or not any(probs):  # off the raster, or a no-data pixel (all probabilities 0)
                return Response({"inside": False, **out})
            best = max(range(len(probs)), key=probs.__getitem__)
            out[str(year)] = {"class": CLASS_ORDER[best], "probabilities": dict(zip(CLASS_ORDER, probs))}
        entropy = sample_raster(settings.RESULTS_DIR / "entropy_2024.tif", lon, lat)
        out["uncertainty_2024"] = entropy[0] if entropy else None
        out["changed"] = out["2020"]["class"] != out["2024"]["class"]
        return Response({"inside": True, **out})


class StudyAreaView(ActorMixin, APIView):
    """The study area outline (Lahore district + 2 km) as one GeoJSON feature. Read-only; the file is fixed by settings."""

    permission_classes = [HasPerm.of("geodata.view_results")]

    def get(self, request):
        path = Path(settings.AOI_PATH)
        try:
            data = json.loads(path.read_text())
            features = [f for f in data.get("features", []) if (f.get("geometry") or {}).get("type") in ("Polygon", "MultiPolygon")]
        except (OSError, ValueError, AttributeError):
            raise NotFound("The study area file is not available.")
        if not features:
            raise NotFound("The study area file has no polygon.")
        return Response(
            {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"name": "Study area"}, "geometry": features[0]["geometry"]}]},
        )


# ---------------------------------------------------------------- tokens and audit


class TokenView(APIView):
    """POST username, password (and otp if enabled) → a signed, expiring bearer token."""

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "token"

    def post(self, request):
        user = authenticate(request, username=request.data.get("username"), password=request.data.get("password"))
        if user is None:
            return Response({"detail": "Wrong username or password."}, status=status.HTTP_401_UNAUTHORIZED)
        device = getattr(user, "totp", None) if hasattr(user, "totp") else None
        if device and device.confirmed and not mfa.verify(device, request.data.get("otp", "")):
            return Response({"detail": "A valid 'otp' code is required for this account."}, status=status.HTTP_401_UNAUTHORIZED)
        set_actor(user)
        record("auth.token_issued", request=request, actor=user, target=user)
        return Response(
            {"token": issue_token(user), "token_type": "Bearer", "expires_in": settings.API_TOKEN_MAX_AGE_SECONDS, "role": role_of(user)}
        )


class TokenRevokeView(ActorMixin, APIView):
    def post(self, request):
        revoke_tokens(request.user)
        record("auth.tokens_revoked", request=request, target=request.user)
        return Response({"detail": "Every token issued to you is now invalid."})


class AuditListView(ActorMixin, APIView):
    permission_classes = [HasPerm.of("audit.view_auditevent")]

    def get(self, request):
        qs = AuditEvent.objects.all()
        action = request.query_params.get("action")
        if action:
            qs = qs.filter(action=action)
        return Response(
            [
                {
                    "timestamp": e.timestamp.isoformat(),
                    "actor": e.actor_username,
                    "action": e.action,
                    "target": f"{e.target_type}:{e.target_id}" if e.target_type else "",
                    "reason": e.reason,
                    "before": e.before,
                    "after": e.after,
                    "geom_before": json.loads(e.geom_before.geojson) if e.geom_before else None,
                    "geom_after": json.loads(e.geom_after.geojson) if e.geom_after else None,
                }
                for e in qs[: limit_of(request)]
            ]
        )

