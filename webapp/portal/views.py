import json
import re
from pathlib import Path
from collections import defaultdict

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.http import FileResponse, Http404, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode
from django.views.decorators.http import require_POST

from accounts.roles import has_role
from audit.log import record
from audit.models import AuditEvent
from geodata import policies, spatial
from geodata.models import LAND_CLASS_LABELS, LAND_CLASSES, HotspotCell, Interpretation, ReferencePoint

from .decorators import permission_required
from .forms import InterpretationForm, ReviewForm

YEARS = (2020, 2024)
RASTER_PREFIXES = ("class_", "entropy_", "worldcover_", "change_2020")
CLASS_ORDER = ("built", "crop", "veg", "bare", "water")
# Figure keys that have a home on a specific page; anything else lands in "Other figures" on the Models page.
CLAIMED_FIGURES = {"shap_summary_built", "shap_waterfall_correct", "shap_waterfall_wrong", "pca", "tsne", "nmf", "confusion", "class_maps", "change_map", "patch_chips"}
FIGURE_NAME = re.compile(r"[a-z0-9_]+\.png")


def home(request):
    cells = HotspotCell.objects.all()
    return render(request, "portal/home.html", {"cell_count": cells.count()})


def services(request):
    ws = settings.GEOSERVER_WORKSPACE
    layers = [
        {
            "name": name,
            "access": access,
            "kind": "raster" if name.split(":", 1)[1].startswith(RASTER_PREFIXES) else "vector",
        }
        for name, access in settings.OGC_LAYER_ACCESS.items()
    ]
    return render(request, "portal/services.html", {"layers": layers, "workspace": ws})


@permission_required("geodata.view_results")
def map_view(request):
    return render(
        request,
        "portal/map.html",
        {
            "workspace": settings.GEOSERVER_WORKSPACE,
            "map_accuracy": _map_accuracy(_metrics()),
            "show_zones": request.user.has_perm("geodata.label_points") or request.user.has_perm("geodata.review_points"),
        },
    )


@permission_required("geodata.view_results")
def results_view(request):
    metrics = None
    path = settings.RESULTS_DIR / "metrics.json"
    if path.exists():
        metrics = json.loads(path.read_text())
    return render(request, "portal/results.html", {"metrics": metrics, "zones": spatial.zone_stats()})


def _metrics():
    path = settings.RESULTS_DIR / "metrics.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except ValueError:
        return None


def _map_accuracy(metrics):
    """Overall accuracy of the 2024 map against checked points, as a percentage string like "77.7", or None."""
    try:
        value = metrics["area_estimate"]["map2024"]["overall_accuracy"]["value"]
        return f"{float(value) * 100:.1f}"
    except (TypeError, KeyError, ValueError):
        return None


@permission_required("geodata.view_results")
def explore_view(request):
    return render(request, "portal/explore.html")


def _figure_urls(metrics):
    """metrics["figures"] maps a key to "figures/<name>.png". Only whitelisted names that exist on disk get a URL."""
    urls = {}
    folder = settings.RESULTS_DIR / "figures"
    figures = (metrics or {}).get("figures")
    if not isinstance(figures, dict):
        return urls
    for key, rel in figures.items():
        name = str(rel).replace("\\", "/").rsplit("/", 1)[-1]
        if FIGURE_NAME.fullmatch(name) and (folder / name).is_file():
            urls[key] = reverse("portal:figure", args=[name])
    return urls


def _transition(metrics, src, dst):
    for t in (metrics or {}).get("transitions_km2") or []:
        if t.get("from") == src and t.get("to") == dst:
            return t
    return None


def _estimate_groups(est):
    """area_estimate is {"classes": {...}, "transitions": {...}, ...detail}. Flat {name: {"km2"}} entries are still accepted."""
    if not isinstance(est, dict):
        return {}, {}
    classes = est.get("classes") if isinstance(est.get("classes"), dict) else {}
    transitions = est.get("transitions") if isinstance(est.get("transitions"), dict) else {}
    flat = {k: v for k, v in est.items() if k not in ("classes", "transitions") and isinstance(v, dict) and v.get("km2") is not None}
    return classes, {**flat, **transitions}


def _area_estimate(metrics, src, dst):
    _, transitions = _estimate_groups((metrics or {}).get("area_estimate"))
    for key in (f"{src}_{dst}", f"{src}_to_{dst}", f"{src}->{dst}"):
        if isinstance(transitions.get(key), dict) and transitions[key].get("km2") is not None:
            return transitions[key]
    return None


@permission_required("geodata.view_results")
def overview_view(request):
    metrics = _metrics()
    headline = None
    if metrics:
        t = _transition(metrics, "crop", "built")
        est = _area_estimate(metrics, "crop", "built")
        if est:
            headline = {"km2": est["km2"], "ci": est.get("ci95_km2"), "estimate": True}
        elif t:
            headline = {"km2": t["km2"], "confident": t.get("km2_confident"), "estimate": False}
    areas = (metrics or {}).get("class_area_km2")
    notes = (metrics or {}).get("data_notes")
    data_notes = [str(n) for n in notes if n] if isinstance(notes, list) else []
    return render(
        request,
        "portal/overview.html",
        {"metrics": metrics, "headline": headline, "has_areas": bool(areas) and isinstance(areas, dict), "data_notes": data_notes, "figs": _figure_urls(metrics)},
    )


def _heat(value, lo, hi):
    share = 0 if hi <= lo else (value - lo) / (hi - lo)
    return {"bg": f"rgba(37,125,224,{0.08 + 0.82 * share:.3f})", "dark": share > 0.55}


def _svm_grid(rows):
    """Pivot [{"C","gamma","score"}] into a C x gamma table with shaded cells."""
    try:
        cs = sorted({r["C"] for r in rows})
        gammas = sorted({r["gamma"] for r in rows})
        score = {(r["C"], r["gamma"]): r["score"] for r in rows}
    except (KeyError, TypeError):
        return None
    values = [v for v in score.values() if v is not None]
    if not values:
        return None
    lo, hi = min(values), max(values)
    best = max(values)
    table = []
    for c in cs:
        cells = []
        for g in gammas:
            v = score.get((c, g))
            cells.append(None if v is None else {"value": v, "best": v == best, **_heat(v, lo, hi)})
        table.append({"c": c, "cells": cells})
    return {"gammas": gammas, "rows": table}


def _unsupervised_rows(block):
    rows = []
    for key, label in (("kmeans", "K-Means"), ("ward", "Ward linkage"), ("dbscan", "DBSCAN"), ("nmf", "NMF"), ("ica", "FastICA")):
        item = block.get(key)
        if isinstance(item, dict):
            rows.append({"name": label, **{k: item.get(k) for k in ("silhouette", "ari", "n_clusters", "noise_share")}})
    return rows


def _mcnemar_sentence(m):
    if not isinstance(m, dict) or m.get("p_value") is None:
        return None
    p = m["p_value"]
    verdict = "a statistically significant difference" if p < 0.05 else "no statistically significant difference"
    return (
        f"McNemar's test, {m.get('model_a', 'model A')} vs {m.get('model_b', 'model B')}: "
        f"{m.get('b')} test pixels only the first got right, {m.get('c')} only the second (p = {p:.3g}), so {verdict} at the 5% level."
    )


@permission_required("geodata.view_results")
def models_view(request):
    metrics = _metrics()
    figs = _figure_urls(metrics)
    ctx = {"metrics": metrics, "figs": figs, "other_figs": [(k.replace("_", " "), u) for k, u in figs.items() if k not in CLAIMED_FIGURES]}
    if metrics:
        unsup = metrics.get("unsupervised")
        ctx["svm_grid"] = _svm_grid(metrics["svm_tuning"]) if isinstance(metrics.get("svm_tuning"), list) else None
        ctx["mcnemar_text"] = _mcnemar_sentence(metrics.get("mcnemar"))
        ctx["unsupervised"] = unsup if isinstance(unsup, dict) else None
        ctx["unsupervised_rows"] = _unsupervised_rows(unsup) if isinstance(unsup, dict) else []
        rules = metrics.get("association_rules")
        ctx["rules"] = (
            [
                {**r, "antecedent": " + ".join(map(str, r.get("antecedent", []))), "consequent": " + ".join(map(str, r.get("consequent", [])))}
                for r in sorted(rules, key=lambda r: -(r.get("lift") or 0))
            ]
            if isinstance(rules, list)
            else []
        )
    return render(request, "portal/models.html", ctx)


@permission_required("geodata.view_results")
def figure_view(request, name):
    """Serves PNGs from RESULTS_DIR/figures only: whitelisted names, resolved path must stay inside the folder."""
    if not FIGURE_NAME.fullmatch(name):
        raise Http404
    folder = (settings.RESULTS_DIR / "figures").resolve()
    path = (folder / name).resolve()
    if path.parent != folder or not path.is_file():
        raise Http404
    response = FileResponse(open(path, "rb"), content_type="image/png")
    response["Cache-Control"] = "private, max-age=3600"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@permission_required("geodata.view_results")
def validation_view(request):
    metrics = _metrics()
    ctx = {"metrics": metrics, "figs": _figure_urls(metrics), "points_url": reverse("api:points")}
    if metrics:
        sanity = metrics.get("sanity")
        ctx["sanity"] = sanity if isinstance(sanity, dict) else None
        if ctx["sanity"] and isinstance(sanity.get("flip_share"), (int, float)):
            ctx["flip_pct"] = round(sanity["flip_share"] * 100, 1)  # assumed to be a 0 to 1 share
        classes, transitions = _estimate_groups(metrics.get("area_estimate"))
        rows = lambda group, fmt: [
            {"name": fmt(k), "km2": v["km2"], "ci": v.get("ci95_km2")} for k, v in group.items() if isinstance(v, dict) and v.get("km2") is not None
        ]
        ctx["area_class_rows"] = rows(classes, lambda k: LAND_CLASS_LABELS.get(k, k))
        ctx["area_rows"] = rows(transitions, lambda k: k.replace("_", " → "))
        ctx["area_pending"] = "area_estimate" in metrics and not (ctx["area_class_rows"] or ctx["area_rows"])
    return render(request, "portal/validation.html", ctx)


@permission_required("geodata.label_points")
def label_queue(request):
    user = request.user
    points = policies.points_in_zone(user) if not user.has_perm("geodata.review_points") else ReferencePoint.objects.all()
    points = points.annotate(
        mine=Count("interpretations", filter=Q(interpretations__interpreter=user)),
    ).order_by("mine", "sample_id")
    return render(
        request,
        "portal/label_queue.html",
        {"points": points, "zone": user.work_zone, "done": sum(1 for p in points if p.mine >= len(YEARS))},
    )


@permission_required("geodata.label_points")
def label_point(request, pk, year):
    if year not in YEARS:
        raise PermissionDenied
    point = get_object_or_404(ReferencePoint, pk=pk)
    allowed, why = policies.can_label(request.user, point)
    existing = Interpretation.objects.filter(point=point, interpreter=request.user, year=year).first()
    if not allowed:
        if not policies.points_visible_to(request.user).filter(pk=pk).exists():
            raise PermissionDenied
        messages.error(request, why)
        return redirect("portal:label_queue")
    if existing is not None:
        ok, _ = policies.can_change_interpretation(request.user, existing)
        if not ok:
            messages.error(request, "This label is locked because the point is resolved.")
            return redirect("portal:label_queue")
    form = InterpretationForm(request.POST or None, instance=existing)
    if request.method == "POST" and form.is_valid():
        before = existing.as_dict() if existing else None
        interp = form.save(commit=False)
        interp.point, interp.interpreter, interp.year = point, request.user, year
        interp.save()
        record("label.update" if before else "label.create", request=request, target=interp, before=before, after=interp.as_dict())
        messages.success(request, f"Saved {point.sample_id} for {year}.")
        nxt = _next_unlabelled(request.user, point)
        return redirect("portal:label_point", pk=nxt[0], year=nxt[1]) if nxt else redirect("portal:label_queue")
    return render(
        request,
        "portal/label_point.html",
        {
            "point": point,
            "year": year,
            "form": form,
            "show_map_class": policies.can_see_map_class(request.user, point),
            "map_class": LAND_CLASS_LABELS.get(getattr(point, f"map_class_{year}"), "unknown"),
        },
    )


def _next_unlabelled(user, current):
    done = set(Interpretation.objects.filter(interpreter=user).values_list("point_id", "year"))
    for p in policies.points_in_zone(user).exclude(resolved_at__isnull=False).order_by("sample_id"):
        for y in YEARS:
            if (p.pk, y) not in done:
                return p.pk, y
    return None


CONFIDENCE_RANK = {"low": 0, "medium": 1, "high": 2}
BULK_REASON = "Bulk approve: accepted interpreter labels"
STATUS_RANK = {"disagree": 0, "agreed": 1, "none": 2, "resolved": 3}
STATUS_CHOICES = [
    ("", "All"),
    ("unresolved", "Unresolved"),
    ("agreed", "Agreed, unresolved"),
    ("disagree", "Interpreters disagree"),
    ("resolved", "Resolved"),
    ("none", "Not labelled"),
]
CONFIDENCE_CHOICES = [("", "Any"), ("low", "Has low"), ("medium_low", "Has medium or low"), ("high", "All high")]
MATCH_CHOICES = [("", "Any"), ("yes", "Yes"), ("no", "No")]
# sort key -> (key function on a row, default direction is ascending)
SORTS = {
    "sample": lambda r: r["point"].sample_id,
    "stratum": lambda r: (r["point"].stratum, r["point"].sample_id),
    "confidence": lambda r: (CONFIDENCE_RANK.get(r["lowest"], 3), r["point"].sample_id),
    "interpreter": lambda r: (", ".join(r["interpreters"]), r["point"].sample_id),
    "status": lambda r: (STATUS_RANK[r["status"]], r["point"].sample_id),
}


def _review_row(point):
    """Summarise one point from its prefetched interpretations (no queries)."""
    labels = list(point.interpretations.all())
    by_year = {y: {i.reference_class for i in labels if i.year == y} for y in YEARS}
    disagree = any(len(v) > 1 for v in by_year.values())
    if point.is_resolved:
        status = "resolved"
    elif disagree:
        status = "disagree"
    elif labels:
        status = "agreed"
    else:
        status = "none"
    both = all(by_year[y] for y in YEARS)
    confidences = {i.confidence for i in labels}
    return {
        "point": point,
        "labels": labels,
        "by_year": by_year,
        "label_2020": [{"label": _lab(c), "differs": c != point.map_class_2020} for c in sorted(by_year[2020])],
        "label_2024": [{"label": _lab(c), "differs": c != point.map_class_2024} for c in sorted(by_year[2024])],
        "interpreters": sorted({i.interpreter.username for i in labels}),
        "status": status,
        "disagree": disagree,
        "lowest": min(confidences, key=CONFIDENCE_RANK.get) if confidences else "",
        "confidences": confidences,
        # None when a year is unlabelled; otherwise whether every label equals the map class.
        "matches": all(by_year[y] <= {getattr(point, f"map_class_{y}")} for y in YEARS) if both else None,
        "approvable": status == "agreed" and both,
        "agreed_class": {y: next(iter(by_year[y])) for y in YEARS if len(by_year[y]) == 1},
    }


def _row_passes(r, f):
    ok_status = {
        "": True,
        "unresolved": r["status"] != "resolved",
        "agreed": r["status"] == "agreed",
        "disagree": r["status"] == "disagree",
        "resolved": r["status"] == "resolved",
        "none": r["status"] == "none",
    }.get(f["status"], True)
    conf = f["confidence"]
    ok_conf = (
        conf == ""
        or (conf == "low" and "low" in r["confidences"])
        or (conf == "medium_low" and bool(r["confidences"] & {"low", "medium"}))
        or (conf == "high" and bool(r["confidences"]) and r["confidences"] == {"high"})
    )
    ok_match = f["matches"] == "" or r["matches"] is (f["matches"] == "yes")
    return (
        ok_status
        and ok_conf
        and ok_match
        and (not f["interpreter"] or f["interpreter"] in r["interpreters"])
        and (not f["stratum"] or r["point"].stratum == f["stratum"])
        and all(not f[f"class_{y}"] or f[f"class_{y}"] in r["by_year"][y] for y in YEARS)
    )


@permission_required("geodata.review_points")
def review_list(request):
    points = ReferencePoint.objects.prefetch_related(Prefetch("interpretations", Interpretation.objects.select_related("interpreter")))
    all_rows = [_review_row(p) for p in points]
    f = {k: request.GET.get(k, "") for k in ("status", "interpreter", "confidence", "stratum", "matches", "class_2020", "class_2024")}
    rows = [r for r in all_rows if _row_passes(r, f)]
    # Default order: unresolved first, disagreements first, most labels first.
    rows.sort(key=lambda r: (r["point"].is_resolved, not r["disagree"], -len(r["labels"]), r["point"].sample_id))
    sort = request.GET.get("sort", "")
    key = sort.lstrip("-")
    if key in SORTS:
        rows.sort(key=SORTS[key], reverse=sort.startswith("-"))
    base = {k: v for k, v in f.items() if v}
    sort_links = {}
    for name in SORTS:
        nxt = f"-{name}" if sort == name else name
        sort_links[name] = {"url": "?" + urlencode({**base, "sort": nxt}), "mark": ("▲" if sort == name else "▼" if sort == f"-{name}" else "")}
    return render(
        request,
        "portal/review_list.html",
        {
            "rows": rows,
            "total": len(all_rows),
            "f": f,
            "sort": sort if key in SORTS else "",
            "sort_links": sort_links,
            "query": urlencode({**base, **({"sort": sort} if key in SORTS else {})}),
            "status_choices": STATUS_CHOICES,
            "confidence_choices": CONFIDENCE_CHOICES,
            "match_choices": MATCH_CHOICES,
            "interpreters": sorted({u for r in all_rows for u in r["interpreters"]}),
            "strata": sorted({r["point"].stratum for r in all_rows if r["point"].stratum}),
            "classes": LAND_CLASSES,
            "default_reason": BULK_REASON,
        },
    )


@require_POST
@permission_required("geodata.review_points")
def review_bulk_approve(request):
    ids = [int(v) for v in request.POST.getlist("points") if v.isdigit()]
    reason = request.POST.get("reason", "").strip() or BULK_REASON
    approved = disagree = resolved = missing = 0
    with transaction.atomic():
        points = ReferencePoint.objects.select_for_update().filter(pk__in=ids).prefetch_related(
            Prefetch("interpretations", Interpretation.objects.select_related("interpreter"))
        )
        for point in points:
            r = _review_row(point)
            if r["status"] == "resolved":
                resolved += 1
            elif r["disagree"]:
                disagree += 1
            elif not r["approvable"]:
                missing += 1
            else:
                before = {"final_class_2020": point.final_class_2020, "final_class_2024": point.final_class_2024}
                point.final_class_2020 = r["agreed_class"][2020]
                point.final_class_2024 = r["agreed_class"][2024]
                point.resolved_by, point.resolved_at = request.user, timezone.now()
                point.save()
                record(
                    "point.resolve",
                    request=request,
                    target=point,
                    before=before,
                    after={"final_class_2020": point.final_class_2020, "final_class_2024": point.final_class_2024},
                    reason=reason,
                )
                approved += 1
    skipped = disagree + resolved + missing
    msg = f"Approved {approved}; skipped {skipped} ({disagree} disagree, {resolved} already resolved, {missing} missing a year)"
    (messages.success if approved else messages.warning)(request, msg)
    # Only the query string is taken from the form, so the redirect is always the local list page.
    query = urlencode(QueryDict(request.POST.get("query", "")).dict())
    return redirect(reverse("portal:review_list") + (f"?{query}" if query else ""))


def _lab(code):
    return LAND_CLASS_LABELS.get(code, "") or "-"


def _comparison(point, labels):
    """Per-year map class vs each interpreter's label, plus a one-line summary and the transition."""
    names = sorted({i.interpreter.username for i in labels})
    years, parts = [], []
    for y in YEARS:
        map_code = getattr(point, f"map_class_{y}")
        mine = {i.interpreter.username: i for i in labels if i.year == y}
        cells = []
        for n in names:
            i = mine.get(n)
            cells.append({"name": n, "label": _lab(i.reference_class) if i else "", "confidence": i.confidence if i else "", "differs": bool(i and i.reference_class != map_code)})
        codes = {i.reference_class for i in mine.values()}
        years.append({"year": y, "map": _lab(map_code), "cells": cells, "codes": codes, "interp_disagree": len(codes) > 1, "agreed": next(iter(codes)) if len(codes) == 1 else ""})
        if not mine:
            parts.append(f"no labels in {y}")
        elif codes == {map_code}:
            parts.append(f"agree in {y}")
        else:
            parts.append(f"differ in {y} (map: {_lab(map_code)}, " + ", ".join(f"{n}: {_lab(i.reference_class)}" for n, i in sorted(mine.items())) + ")")
    summary = "Map and " + (", ".join(names) if names else "no interpreter") + " " + "; ".join(parts) + "."
    transitions = [("Map", f"{_lab(point.map_class_2020)} → {_lab(point.map_class_2024)}")]
    for n in names:
        a, b = (next((i.reference_class for i in labels if i.year == y and i.interpreter.username == n), "") for y in YEARS)
        transitions.append((n, f"{_lab(a)} → {_lab(b)}"))
    return {"names": names, "years": years, "summary": summary, "transitions": transitions}


@permission_required("geodata.review_points")
def review_chip(request, pk):
    path = (Path(settings.LABEL_CHIPS_DIR) / f"{pk}.png").resolve()
    if path.parent != Path(settings.LABEL_CHIPS_DIR).resolve() or not path.is_file():
        raise Http404
    response = FileResponse(open(path, "rb"), content_type="image/png")
    response["Cache-Control"] = "private, max-age=3600"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@permission_required("geodata.review_points")
def review_point(request, pk):
    point = get_object_or_404(ReferencePoint, pk=pk)
    labels = list(point.interpretations.select_related("interpreter").order_by("year", "interpreter__username"))
    comparison = _comparison(point, labels)
    # Never pre-fill the map's class: only a saved final class or an agreed interpreter class.
    initial = {f"final_class_{y['year']}": getattr(point, f"final_class_{y['year']}") or y["agreed"] for y in comparison["years"]}
    form = ReviewForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        before = {"final_class_2020": point.final_class_2020, "final_class_2024": point.final_class_2024}
        point.final_class_2020 = form.cleaned_data["final_class_2020"]
        point.final_class_2024 = form.cleaned_data["final_class_2024"]
        point.resolved_by, point.resolved_at = request.user, timezone.now()
        point.save()
        record(
            "point.resolve",
            request=request,
            target=point,
            before=before,
            after={"final_class_2020": point.final_class_2020, "final_class_2024": point.final_class_2024},
            reason=form.cleaned_data["reason"],
        )
        messages.success(request, f"{point.sample_id} resolved.")
        return redirect("portal:review_list")
    dates = {y: next((str(i.imagery_date) for i in labels if i.year == y and i.imagery_date), "date unknown") for y in YEARS}
    chip_exists = (Path(settings.LABEL_CHIPS_DIR) / f"{point.pk}.png").is_file()
    ctx = {"point": point, "labels": labels, "form": form, "cmp": comparison, "chip_exists": chip_exists, "chip_dates": dates}
    return render(request, "portal/review_point.html", ctx)


@permission_required("audit.view_auditevent")
def audit_view(request):
    qs = AuditEvent.objects.all()
    action = request.GET.get("action")
    if action:
        qs = qs.filter(action=action)
    actions = AuditEvent.objects.values_list("action", flat=True).distinct().order_by("action")
    return render(request, "portal/audit.html", {"events": qs[:300], "actions": actions, "selected": action})


def forbidden(request, exception=None):
    return render(request, "portal/403.html", {"signed_in": request.user.is_authenticated, "is_registered_only": request.user.is_authenticated and not has_role(request.user, "viewer")}, status=403)
