"""SYNTHETIC validation results for testing the Validation page before the pipeline exists.

Every number here is invented. The file it writes carries "demo": true, and the page
shows a warning while it is loaded. Replace it with the pipeline's real metrics.json.
"""
import json
import math
import random

from django.contrib.gis.geos import Point, Polygon

CLASSES = ["built", "crop", "veg", "bare", "water"]


def demo_metrics(rng: random.Random) -> dict:
    # Rows = reference class, columns = predicted class, pixels in the locked test blocks.
    confusion = [
        [8120, 640, 150, 610, 20],
        [710, 9480, 520, 380, 30],
        [190, 830, 3120, 110, 60],
        [690, 420, 90, 1980, 15],
        [25, 40, 55, 20, 1460],
    ]
    per_class = []
    for i, cls in enumerate(CLASSES):
        tp = confusion[i][i]
        support = sum(confusion[i])
        predicted = sum(row[i] for row in confusion)
        precision, recall = tp / predicted, tp / support
        f1 = 2 * precision * recall / (precision + recall)
        per_class.append({"class": cls, "precision": round(precision, 3), "recall": round(recall, 3), "f1": round(f1, 3), "support": support})
    total = sum(map(sum, confusion))
    overall = sum(confusion[i][i] for i in range(5)) / total
    macro_f1 = sum(c["f1"] for c in per_class) / 5
    return {
        "demo": True,
        "note": "SYNTHETIC numbers for testing the page. Not results.",
        "final_model": "XGBoost (Optuna)",
        "classes": CLASSES,
        "confusion_matrix": confusion,
        "per_class": per_class,
        "validation_schemes": [
            {"scheme": "In-sample", "macro_f1_mean": 0.991, "macro_f1_std": 0.0},
            {"scheme": "Random holdout", "macro_f1_mean": 0.947, "macro_f1_std": 0.0},
            {"scheme": "Random k-fold", "macro_f1_mean": 0.949, "macro_f1_std": 0.004},
            {"scheme": "Stratified k-fold", "macro_f1_mean": 0.950, "macro_f1_std": 0.003},
            {"scheme": "Spatial block k-fold", "macro_f1_mean": 0.842, "macro_f1_std": 0.031},
            {"scheme": "Leave-one-block-out", "macro_f1_mean": 0.829, "macro_f1_std": 0.082},
            {"scheme": "Locked test blocks", "macro_f1_mean": round(macro_f1, 3), "macro_f1_std": 0.0},
        ],
        "models": [
            {"name": "Majority class", "cv_macro_f1_mean": 0.112, "cv_macro_f1_std": 0.006, "test_macro_f1": 0.110, "test_overall_accuracy": 0.381},
            {"name": "Logistic regression (L2)", "cv_macro_f1_mean": 0.701, "cv_macro_f1_std": 0.034, "test_macro_f1": 0.694, "test_overall_accuracy": 0.752},
            {"name": "Random Forest", "cv_macro_f1_mean": 0.826, "cv_macro_f1_std": 0.030, "test_macro_f1": 0.815, "test_overall_accuracy": 0.842},
            {"name": "RBF SVM", "cv_macro_f1_mean": 0.809, "cv_macro_f1_std": 0.033, "test_macro_f1": 0.801, "test_overall_accuracy": 0.831},
            {"name": "MLP", "cv_macro_f1_mean": 0.812, "cv_macro_f1_std": 0.029, "test_macro_f1": 0.806, "test_overall_accuracy": 0.835},
            {"name": "XGBoost (Optuna)", "cv_macro_f1_mean": 0.842, "cv_macro_f1_std": 0.031, "test_macro_f1": round(macro_f1, 3), "test_overall_accuracy": round(overall, 3)},
            {"name": "Stacking ensemble", "cv_macro_f1_mean": 0.845, "cv_macro_f1_std": 0.029, "test_macro_f1": round(macro_f1 + 0.003, 3), "test_overall_accuracy": round(overall + 0.002, 3)},
        ],
    }


def demo_blocks(rng: random.Random, aoi, fronts, metric_srid: int, size_m: int = 2000):
    """A 2 km grid over the AOI; accuracy is lower near the (synthetic) growth fronts."""
    sw = Point(aoi[0], aoi[1], srid=4326)
    ne = Point(aoi[2], aoi[3], srid=4326)
    sw.transform(metric_srid)
    ne.transform(metric_srid)
    blocks = []
    nx = int((ne.x - sw.x) // size_m)
    ny = int((ne.y - sw.y) // size_m)
    for i in range(nx):
        for j in range(ny):
            x0, y0 = sw.x + i * size_m, sw.y + j * size_m
            cell = Polygon.from_bbox((x0, y0, x0 + size_m, y0 + size_m))
            cell.srid = metric_srid
            cell.transform(4326)
            c = cell.centroid
            near = min(math.hypot(c.x - fx, c.y - fy) / spread for fx, fy, spread in fronts)
            accuracy = 0.93 - 0.18 * math.exp(-near) + rng.gauss(0, 0.025)
            accuracy = min(0.99, max(0.55, accuracy))
            fold = 0 if rng.random() < 0.2 else rng.randint(1, 5)
            blocks.append(
                {
                    "block_id": f"B{i:02d}_{j:02d}",
                    "fold": fold,
                    "n_test": rng.randint(150, 1800),
                    "accuracy": round(accuracy, 3),
                    "macro_f1": round(max(0.4, accuracy - rng.uniform(0.03, 0.09)), 3),
                    "geom": cell,
                }
            )
    return blocks


def write_metrics(path, rng):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(demo_metrics(rng), indent=2))
