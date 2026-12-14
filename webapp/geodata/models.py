from django.conf import settings
from django.contrib.gis.db import models

LAND_CLASSES = [
    ("built", "Built-up"),
    ("crop", "Cropland"),
    ("veg", "Vegetation"),
    ("bare", "Bare"),
    ("water", "Water"),
]
LAND_CLASS_LABELS = dict(LAND_CLASSES)
EPOCHS = [(2020, "2020"), (2024, "2024")]


class DataRelease(models.Model):
    """One load of results. Demo releases are synthetic and flagged on every page."""

    name = models.CharField(max_length=100)
    is_demo = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    loaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-loaded_at"]

    def __str__(self):
        return f"{self.name}{' (demo)' if self.is_demo else ''}"


class ChangePatch(models.Model):
    """A connected area that changed class between two epochs (from the pipeline's change map)."""

    release = models.ForeignKey(DataRelease, on_delete=models.CASCADE, related_name="patches")
    geom = models.MultiPolygonField(srid=4326)
    from_class = models.CharField(max_length=10, choices=LAND_CLASSES, db_index=True)
    to_class = models.CharField(max_length=10, choices=LAND_CLASSES, db_index=True)
    epoch_from = models.PositiveSmallIntegerField(default=2020)
    epoch_to = models.PositiveSmallIntegerField(default=2024)
    # Computed in PostGIS after ST_Transform to UTM 43N, never from degrees.
    area_m2 = models.FloatField(null=True, blank=True)
    mean_confidence = models.FloatField(null=True, blank=True)

    class Meta:
        permissions = [
            ("view_results", "Can view full-resolution results"),
            ("run_process", "Can run server-side analyses"),
        ]


class HotspotCell(models.Model):
    """1 km grid cell with the share converted from cropland to built-up.

    Aggregated, so it is the layer the public sees.
    """

    release = models.ForeignKey(DataRelease, on_delete=models.CASCADE, related_name="cells")
    geom = models.PolygonField(srid=4326)
    converted_m2 = models.FloatField()
    cell_m2 = models.FloatField()
    share = models.FloatField()


class ReferencePoint(models.Model):
    """A stratified random sample point for accuracy assessment (Olofsson et al. 2014).

    The map classes are hidden from interpreters until they submit their own label
    (blind interpretation), so the map cannot bias the reference data.
    """

    release = models.ForeignKey(DataRelease, null=True, blank=True, on_delete=models.CASCADE, related_name="points")
    sample_id = models.CharField(max_length=32, unique=True)
    geom = models.PointField(srid=4326)
    stratum = models.CharField(max_length=40)
    map_class_2020 = models.CharField(max_length=10, choices=LAND_CLASSES, blank=True)
    map_class_2024 = models.CharField(max_length=10, choices=LAND_CLASSES, blank=True)
    final_class_2020 = models.CharField(max_length=10, choices=LAND_CLASSES, blank=True)
    final_class_2024 = models.CharField(max_length=10, choices=LAND_CLASSES, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="resolved_points"
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="created_points"
    )

    class Meta:
        ordering = ["sample_id"]
        permissions = [
            ("label_points", "Can label reference points in own work zone"),
            ("review_points", "Can review and resolve reference points"),
            ("view_all_interpretations", "Can see every interpreter's labels"),
        ]

    def __str__(self):
        return self.sample_id

    @property
    def is_resolved(self) -> bool:
        return self.resolved_at is not None


class Interpretation(models.Model):
    """One interpreter's label for one point and one year. Owned by the interpreter."""

    IMAGERY_SOURCES = [
        ("wayback", "Esri World Imagery Wayback"),
        ("gep", "Google Earth Pro historical imagery"),
        ("s2", "Sentinel-2 composite"),
    ]
    CONFIDENCE = [("high", "High"), ("medium", "Medium"), ("low", "Low")]

    point = models.ForeignKey(ReferencePoint, on_delete=models.CASCADE, related_name="interpretations")
    interpreter = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="interpretations")
    year = models.PositiveSmallIntegerField(choices=EPOCHS)
    reference_class = models.CharField(max_length=10, choices=LAND_CLASSES)
    imagery_source = models.CharField(max_length=10, choices=IMAGERY_SOURCES)
    imagery_date = models.DateField(null=True, blank=True)
    confidence = models.CharField(max_length=10, choices=CONFIDENCE, default="medium")
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["point", "year", "interpreter"]
        constraints = [
            models.UniqueConstraint(fields=["point", "interpreter", "year"], name="one_label_per_interpreter_year")
        ]

    def as_dict(self):
        return {
            "id": self.pk,
            "point": self.point_id,
            "interpreter": self.interpreter.get_username(),
            "year": self.year,
            "reference_class": self.reference_class,
            "imagery_source": self.imagery_source,
            "imagery_date": self.imagery_date.isoformat() if self.imagery_date else None,
            "confidence": self.confidence,
            "comment": self.comment,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class AdminUnit(models.Model):
    """Administrative areas (tehsils, union councils) used to summarise change by place.

    Loaded with `python manage.py load_admin_units`. Demo units are a synthetic grid.
    """

    name = models.CharField(max_length=120)
    level = models.CharField(max_length=20, default="ADM3", help_text="e.g. ADM2 district, ADM3 tehsil")
    source = models.CharField(max_length=200, blank=True)
    is_demo = models.BooleanField(default=False)
    geom = models.MultiPolygonField(srid=4326)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class ValidationBlock(models.Model):
    """A 2 km block from the spatial cross-validation, with how well the model did there.

    fold 1-5 = cross-validation fold; fold 0 = the locked test blocks.
    """

    release = models.ForeignKey(DataRelease, on_delete=models.CASCADE, related_name="blocks")
    block_id = models.CharField(max_length=32)
    fold = models.PositiveSmallIntegerField()
    n_test = models.PositiveIntegerField(default=0, help_text="Test pixels scored in this block")
    accuracy = models.FloatField(null=True, blank=True)
    macro_f1 = models.FloatField(null=True, blank=True)
    geom = models.PolygonField(srid=4326)

    class Meta:
        ordering = ["block_id"]
