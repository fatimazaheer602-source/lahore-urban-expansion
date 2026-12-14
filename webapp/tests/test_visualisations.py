"""Overview and Models pages, the figures endpoint, and the Validation additions."""
import json
import random
import tempfile
from pathlib import Path

from django.conf import settings
from django.test import override_settings
from django.urls import reverse

from geodata import demo_ml

from .base import ProjectTestCase

PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d4944415478da63f8ffff3f0005fe02fea7d6a7b50000000049454e44ae426082")
CLASSES = ["built", "crop", "veg", "bare", "water"]


def full_metrics():
    """The synthetic metrics plus every extra key the pipeline contract adds."""
    m = demo_ml.demo_metrics(random.Random(1))
    m["demo"] = False
    for i, model in enumerate(m["models"]):
        model.update(fit_seconds=1.5 * (i + 1), mapable=i != 6)
    m["models"][0]["cv_macro_f1_mean"] = None
    m["models"][0]["cv_macro_f1_std"] = None
    curve = lambda n: [{"eval": k, "score": 0.7 + k / 500, "best_so_far": 0.7 + k / 500, "seconds": 2.0, "params": {"depth": k}} for k in range(1, n + 1)]
    m["tuning"] = {"grid": curve(5), "random": curve(5), "optuna": curve(5)}
    m["feature_importance"] = [{"feature": f"f{i}", "gain": 1 / (i + 1), "permutation_mean": 0.3 / (i + 1), "permutation_std": 0.01} for i in range(20)]
    m["roc"] = {c: {"auc": 0.97, "fpr": [0, 0.1, 1], "tpr": [0, 0.9, 1]} for c in CLASSES}
    m["pr"] = {c: {"ap": 0.9, "recall": [0, 0.5, 1], "precision": [1, 0.9, 0.6]} for c in CLASSES}
    m["class_area_km2"] = {y: {c: 100.0 + i * 10 + int(y) % 7 for i, c in enumerate(CLASSES)} for y in ("2020", "2021", "2024")}
    m["transitions_km2"] = [{"from": "crop", "to": "built", "km2": 123.4, "km2_confident": 100.2}, {"from": "veg", "to": "bare", "km2": 5.0, "km2_confident": 4.0}]
    m["svm_tuning"] = [{"C": c, "gamma": g, "score": 0.7 + 0.01 * c + g} for c in (1, 10) for g in (0.01, 0.1)]
    m["scaling_experiment"] = [{"model": "RBF SVM", "scaled": s, "cv_macro_f1_mean": 0.8 if s else 0.4} for s in (True, False)]
    m["l1_l2"] = {"l1_nonzero": {c: 5 for c in CLASSES}, "l2_nonzero": {c: 20 for c in CLASSES}}
    m["mcnemar"] = {"model_a": "XGBoost", "model_b": "Random Forest", "b": 30, "c": 12, "p_value": 0.0123, "note": "Pixels are not independent; read p as a rough guide."}
    m["unsupervised"] = {
        "pca_explained": [0.6, 0.2, 0.1],
        "kmeans": {"silhouette": 0.41, "ari": 0.35},
        "ward": {"silhouette": 0.38, "ari": 0.3},
        "dbscan": {"silhouette": 0.2, "ari": 0.1, "n_clusters": 4, "noise_share": 0.12},
        "nmf": {"silhouette": None, "ari": 0.22},
        "ica": {"silhouette": 0.1, "ari": 0.05},
    }
    m["sanity"] = {"worldcover_agreement_test": 0.87, "flip_share": 0.034, "largest_patches": [{"rank": 1, "from": "crop", "to": "built", "area_ha": 250.5, "lon": 74.3, "lat": 31.5}]}
    m["association_rules"] = [{"antecedent": ["near_road", "high_crop"], "consequent": ["new_built"], "support": 0.1, "confidence": 0.6, "lift": 2.4}]
    m["area_estimate"] = {"classes": {"built": {"km2": 410.0, "ci95_km2": 20.5}, "crop": {"km2": 900.0, "ci95_km2": 30.0}}, "transitions": {"crop_built": {"km2": 130.0, "ci95_km2": 12.5}}, "n_points": 400}
    m["figures"] = {k: f"figures/{k}.png" for k in ("shap_summary_built", "shap_waterfall_correct", "shap_waterfall_wrong", "pca", "tsne", "nmf", "confusion", "class_maps", "change_map", "patch_chips", "extra_one")}
    m["figures"]["missing_file"] = "figures/not_on_disk.png"
    m["figures"]["bad_name"] = "figures/Bad-Name.png"
    m["baseline_year"] = 2020
    m["data_notes"] = ["Spring 2019 was too cloudy, so the baseline is 2020."]
    m["notes"] = "Fixture notes."
    m["timings"] = {"features": 12.0}
    return m


class ResultsDirMixin:
    def use_results(self, metrics=None, figures=True):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        if metrics is not None:
            (root / "metrics.json").write_text(json.dumps(metrics))
        if figures:
            (root / "figures").mkdir()
            for k in ("shap_summary_built", "shap_waterfall_correct", "shap_waterfall_wrong", "pca", "tsne", "nmf", "confusion", "class_maps", "change_map", "patch_chips", "extra_one"):
                (root / "figures" / f"{k}.png").write_bytes(PNG)
        override = override_settings(RESULTS_DIR=root)
        override.enable()
        self.addCleanup(override.disable)
        return root


PAGES = ["portal:overview", "portal:models", "portal:validation"]


class PagePermissionTests(ResultsDirMixin, ProjectTestCase):
    def test_anonymous_goes_to_login_and_registered_is_refused(self):
        self.use_results(full_metrics())
        for name in PAGES:
            url = reverse(name)
            self.assertEqual(self.client.get(url).status_code, 302, name)
            self.assertEqual(self.as_user("registered").get(url).status_code, 403, name)
            self.client.logout()

    def test_every_role_from_viewer_up_can_open_them(self):
        self.use_results(full_metrics())
        for user in ("viewer", "interp_w", "reviewer", "admin"):
            for name in PAGES:
                self.assertEqual(self.as_user(user).get(reverse(name)).status_code, 200, f"{user} {name}")

    def test_nav_links_for_viewer(self):
        page = self.as_user("viewer").get(reverse("portal:home"))
        self.assertContains(page, reverse("portal:overview"))
        self.assertContains(page, reverse("portal:models"))


class SyntheticMetricsTests(ResultsDirMixin, ProjectTestCase):
    """The seed_demo metrics.json has none of the extra keys: every new section must stay out of the page."""

    def test_pages_render_without_extra_keys(self):
        self.use_results(demo_ml.demo_metrics(random.Random(1)), figures=False)
        client = self.as_user("viewer")
        overview = client.get(reverse("portal:overview"))
        self.assertContains(overview, "Synthetic numbers")
        self.assertNotContains(overview, 'id="headline"')
        self.assertNotContains(overview, "area-chart")
        self.assertNotContains(overview, "Data notes")
        self.assertContains(overview, "How the map was made")  # the diagram is static
        models = client.get(reverse("portal:models"))
        for hidden in ("tuning-chart", "importance-chart", "svm-heat", "scaling-chart", "l1l2-chart", "pca-chart", "Association rules", "SHAP", "McNemar"):
            self.assertNotContains(models, hidden)
        self.assertContains(models, "f1-chart")
        validation = client.get(reverse("portal:validation"))
        for hidden in ("roc-chart", "pr-chart", "card-sanity", "card-area"):
            self.assertNotContains(validation, hidden)
        self.assertContains(validation, "ref-map")

    def test_pages_render_without_metrics_file(self):
        self.use_results(None, figures=False)
        for name in PAGES:
            self.assertContains(self.as_user("viewer").get(reverse(name)), "metrics.json is not in the results folder yet")


class FullMetricsTests(ResultsDirMixin, ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.use_results(full_metrics())

    def test_overview_headline_uses_the_sample_estimate_when_present(self):
        page = self.as_user("viewer").get(reverse("portal:overview"))
        self.assertContains(page, "130.0 ± 12.5 km²")
        self.assertContains(page, "95% confidence interval")
        self.assertContains(page, 'id="area-chart"')
        self.assertContains(page, "Spring 2019 was too cloudy")
        self.assertContains(page, "2020 to 2024")

    def test_overview_headline_is_labelled_a_pixel_count_without_estimate(self):
        m = full_metrics()
        m["area_estimate"] = None
        (settings.RESULTS_DIR / "metrics.json").write_text(json.dumps(m))
        page = self.as_user("viewer").get(reverse("portal:overview"))
        self.assertContains(page, "123.4 km²")
        self.assertContains(page, "Pixel count, not yet the sample-based estimate")
        self.assertNotContains(page, "95% confidence interval")

    def test_flat_area_estimate_still_accepted(self):
        m = full_metrics()
        m["area_estimate"] = {"crop_built": {"km2": 77.0, "ci95_km2": 5.0}}
        (settings.RESULTS_DIR / "metrics.json").write_text(json.dumps(m))
        client = self.as_user("viewer")
        self.assertContains(client.get(reverse("portal:overview")), "77.0 ± 5.0 km²")
        self.assertContains(client.get(reverse("portal:validation")), "77.0")

    def test_models_page_has_every_section(self):
        page = self.as_user("viewer").get(reverse("portal:models"))
        for marker in ("f1-chart", "cost-chart", "tuning-chart", "importance-chart", "svm-heat", "scaling-chart", "l1l2-chart", "pca-chart",
                       "Association rules", "near_road + high_crop", "test, XGBoost vs Random Forest", "p = 0.0123", "Fixture notes.", "Pixels are not independent"):
            self.assertContains(page, marker)
        self.assertContains(page, reverse("portal:figure", args=["shap_summary_built.png"]))
        self.assertContains(page, reverse("portal:figure", args=["extra_one.png"]))  # unclaimed figure goes under "Other figures"

    def test_figure_urls_skip_missing_files_and_bad_names(self):
        page = self.as_user("viewer").get(reverse("portal:models"))
        self.assertNotContains(page, 'src="/figures/not_on_disk')
        self.assertNotContains(page, "/figures/Bad")
        self.assertEqual(page.content.decode().count("<img src=\"/figures/"), 7)  # 3 SHAP, 3 unsupervised, 1 other

    def test_validation_additions(self):
        page = self.as_user("viewer").get(reverse("portal:validation"))
        for marker in ("roc-chart", "pr-chart", "card-sanity", "3.4%", "250.5", "card-area", "130.0", "410.0", "Built-up", "ref-map"):
            self.assertContains(page, marker)

    def test_lobo_scheme_is_in_the_scheme_data_and_matched_by_the_chart_rule(self):
        page = self.as_user("viewer").get(reverse("portal:validation"))
        self.assertContains(page, "Leave-one-block-out")
        js = (Path(settings.BASE_DIR) / "static/js/validation.js").read_text()
        self.assertIn("block|spatial|locked", js)  # "Leave-one-block-out" contains "block", so it gets the spatial colour

    def test_null_cv_score_does_not_break_the_page(self):
        self.assertEqual(self.as_user("viewer").get(reverse("portal:models")).status_code, 200)


class FigureEndpointTests(ResultsDirMixin, ProjectTestCase):
    def setUp(self):
        super().setUp()
        self.root = self.use_results(full_metrics())

    def url(self, name):
        return reverse("portal:figure", args=[name])

    def test_serves_png_with_headers(self):
        r = self.as_user("viewer").get(self.url("pca.png"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "image/png")
        self.assertIn("max-age", r["Cache-Control"])
        self.assertEqual(b"".join(r.streaming_content), PNG)

    def test_anonymous_is_refused_and_registered_is_forbidden(self):
        self.assertEqual(self.client.get(self.url("pca.png")).status_code, 302)
        self.assertEqual(self.as_user("registered").get(self.url("pca.png")).status_code, 403)

    def test_non_whitelisted_names_are_refused(self):
        (self.root / "figures" / "notes.txt").write_text("x")
        (self.root / "figures" / "Upper.png").write_bytes(PNG)
        (self.root / "figures" / "a-b.png").write_bytes(PNG)
        client = self.as_user("viewer")
        for name in ("notes.txt", "Upper.png", "a-b.png", "pca.PNG", "pca.png.txt", "missing.png", ".png"):
            self.assertEqual(client.get(self.url(name)).status_code, 404, name)

    def test_path_traversal_is_refused(self):
        (self.root / "secret.png").write_bytes(PNG)
        client = self.as_user("viewer")
        for raw in ("../secret.png", "..%2Fsecret.png", "%2e%2e/secret.png", "..%5Csecret.png", "figures/../secret.png", "pca.png%00"):
            self.assertIn(client.get(f"/figures/{raw}").status_code, (404, 400), raw)

    def test_symlink_leaving_the_folder_is_refused(self):
        outside = self.root / "outside.png"
        outside.write_bytes(PNG)
        (self.root / "figures" / "link.png").symlink_to(outside)
        self.assertEqual(self.as_user("viewer").get(self.url("link.png")).status_code, 404)


class ReferencePointPayloadTests(ProjectTestCase):
    def test_viewer_sees_map_class_only_for_resolved_points(self):
        from django.utils import timezone

        from accounts.actor import acting_as

        with acting_as("system"):
            self.point_w.final_class_2024 = "built"
            self.point_w.resolved_by, self.point_w.resolved_at = self.users["reviewer"], timezone.now()
            self.point_w.save()
        rows = {r["sample_id"]: r for r in self.as_user("viewer").get(reverse("api:points")).json()}
        self.assertEqual((rows["T-W1"]["map_class_2024"], rows["T-W1"]["final_class_2024"]), ("built", "built"))
        self.assertNotIn("map_class_2024", rows["T-E1"])  # unresolved: still hidden from a viewer


class OgcAndMapTests(ProjectTestCase):
    def test_new_layers_are_registered_for_viewers(self):
        from geodata.ogc import layer_allowed

        for layer in ("worldcover_2021", "change_2020_2024"):
            name = f"{settings.GEOSERVER_WORKSPACE}:{layer}"
            self.assertEqual(settings.OGC_LAYER_ACCESS[name], "viewer")
            self.assertTrue(layer_allowed(name, "viewer"))
            self.assertFalse(layer_allowed(name, "registered"))
            self.assertFalse(layer_allowed(name, "anonymous"))
        services = self.client.get(reverse("portal:services"))
        self.assertContains(services, "lahore:worldcover_2021")
        self.assertContains(services, "lahore:change_2020_2024")

    def test_map_page_lists_the_layers(self):
        js = (Path(settings.BASE_DIR) / "static/js/map.js").read_text()
        self.assertIn('wms("worldcover_2021")', js)
        self.assertIn('wms("change_2020_2024")', js)
        self.assertContains(self.as_user("viewer").get(reverse("portal:map")), "WorldCover 2021 — reference data, not a prediction")

    def test_geoserver_files_mention_the_new_layers(self):
        root = Path(settings.BASE_DIR) / "geoserver"
        self.assertIn("lahore.worldcover_2021.r=", (root / "security/layers.properties").read_text())
        self.assertIn("lahore.change_2020_2024.r=", (root / "security/layers.properties").read_text())
        self.assertIn("worldcover_2021_grid.tif", (root / "setup_geoserver.py").read_text())
        for sld in ("worldcover.sld", "change.sld"):
            self.assertTrue((root / "styles" / sld).exists())
