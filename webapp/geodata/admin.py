from django.contrib import admin
from django.contrib.gis.admin import GISModelAdmin

from .models import ChangePatch, DataRelease, HotspotCell, Interpretation, ReferencePoint


@admin.register(DataRelease)
class DataReleaseAdmin(admin.ModelAdmin):
    list_display = ("name", "is_demo", "loaded_at")


@admin.register(ChangePatch)
class ChangePatchAdmin(GISModelAdmin):
    list_display = ("id", "from_class", "to_class", "area_m2", "mean_confidence", "release")
    list_filter = ("from_class", "to_class", "release")


@admin.register(HotspotCell)
class HotspotCellAdmin(GISModelAdmin):
    list_display = ("id", "share", "converted_m2", "release")


class InterpretationInline(admin.TabularInline):
    model = Interpretation
    extra = 0
    readonly_fields = ("interpreter", "year", "reference_class", "imagery_source", "imagery_date", "confidence", "comment")
    can_delete = False


@admin.register(ReferencePoint)
class ReferencePointAdmin(GISModelAdmin):
    list_display = ("sample_id", "stratum", "map_class_2024", "final_class_2024", "resolved_at")
    list_filter = ("stratum", "resolved_at")
    search_fields = ("sample_id",)
    inlines = [InterpretationInline]
