from django import forms

from geodata.models import LAND_CLASSES, Interpretation


class InterpretationForm(forms.ModelForm):
    class Meta:
        model = Interpretation
        fields = ["reference_class", "imagery_source", "imagery_date", "confidence", "comment"]
        widgets = {
            "imagery_date": forms.DateInput(attrs={"type": "date"}),
            "comment": forms.Textarea(attrs={"rows": 2}),
        }
        labels = {"reference_class": "What is on the ground at this pixel?"}


class ReviewForm(forms.Form):
    final_class_2020 = forms.ChoiceField(choices=[("", "---------"), *LAND_CLASSES], label="Final class, 2020")
    final_class_2024 = forms.ChoiceField(choices=[("", "---------"), *LAND_CLASSES], label="Final class, 2024")
    reason = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}), help_text="Kept in the audit log.")
