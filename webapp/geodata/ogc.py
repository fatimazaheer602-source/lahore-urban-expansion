"""Gateway in front of GeoServer's WMS and WFS.

GeoServer is the OGC provider; the browser and QGIS are consumers. Putting Django in
between gives three things:
  1. one sign-in: the same session or token and the same roles decide who sees which layer;
  2. same origin: the map page calls /ogc/wms, so no CORS set-up is needed;
  3. read-only: transactions (WFS-T) and admin requests never pass through.
GeoServer's own layer security (geoserver/security/layers.properties) still applies
behind the gateway, so reaching GeoServer directly does not bypass the rules.
"""
import base64
import re
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseForbidden, HttpResponseNotAllowed

from accounts.roles import RANK, role_of
from accounts.tokens import read_token

ALLOWED_REQUESTS = {
    "wms": {"getcapabilities", "getmap", "getfeatureinfo", "getlegendgraphic"},
    "wfs": {"getcapabilities", "describefeaturetype", "getfeature"},
}
LAYER_PARAMS = ("layers", "query_layers", "typename", "typenames", "layer")
TIMEOUT_SECONDS = 30


def _caller(request):
    if request.user.is_authenticated:
        return request.user
    header = request.META.get("HTTP_AUTHORIZATION", "")
    if header.lower().startswith("bearer "):
        try:
            return read_token(header.split(" ", 1)[1].strip())
        except Exception:  # noqa: BLE001 - any token problem means anonymous
            return None
    return None


def _requested_layers(params) -> list[str]:
    layers = []
    for key, value in params.items():
        if key.lower() in LAYER_PARAMS and value:
            layers += [v.strip() for v in re.split(r"[,\s]+", value) if v.strip()]
    return layers


def layer_allowed(layer: str, role: str) -> bool:
    needed = settings.OGC_LAYER_ACCESS.get(layer)
    if needed is None:
        return False  # deny by default: unknown layers are refused
    if needed == "public":
        return True
    return RANK.get(role, -2) >= RANK[needed]


def ogc_gateway(request, service: str):
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])
    service = service.lower()
    if service not in ALLOWED_REQUESTS:
        return HttpResponseBadRequest("Service must be wms or wfs.")
    params = {k: v for k, v in request.GET.items()}
    req = next((v for k, v in params.items() if k.lower() == "request"), "").lower()
    if req not in ALLOWED_REQUESTS[service]:
        return HttpResponseForbidden(f"Request '{req or '(none)'}' is not offered through this gateway.")

    role = role_of(_caller(request))
    layers = _requested_layers(params)
    if req != "getcapabilities" and not layers:
        return HttpResponseBadRequest("Name the layer(s) with LAYERS or TYPENAMES.")
    refused = [layer for layer in layers if not layer_allowed(layer, role)]
    if refused:
        return HttpResponseForbidden(f"Not allowed for your role: {', '.join(refused)}")

    url = f"{settings.GEOSERVER_URL}/{settings.GEOSERVER_WORKSPACE}/{service}?{urllib.parse.urlencode(params)}"
    upstream = urllib.request.Request(url, headers={"User-Agent": "lulc-ogc-gateway"})
    user, password = getattr(settings, "GEOSERVER_GATEWAY_USER", ""), getattr(settings, "GEOSERVER_GATEWAY_PASSWORD", "")
    if user:
        upstream.add_header("Authorization", "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode())
    try:
        with urllib.request.urlopen(upstream, timeout=TIMEOUT_SECONDS) as resp:  # noqa: S310 - fixed, configured host
            body = resp.read()
            content_type = resp.headers.get("Content-Type", "application/octet-stream")
            status = resp.status
    except urllib.error.HTTPError as exc:
        body, content_type, status = exc.read(), exc.headers.get("Content-Type", "text/plain"), exc.code
    except (urllib.error.URLError, TimeoutError):
        return HttpResponse("GeoServer is not reachable.", status=502, content_type="text/plain")
    response = HttpResponse(body, status=status, content_type=content_type)
    response["Cache-Control"] = "public, max-age=300" if all(layer_allowed(x, "anonymous") for x in layers) else "private, max-age=300"
    return response
