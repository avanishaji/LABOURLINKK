from django import forms
from django.utils.translation import gettext_lazy as _

from accounts.forms import BootstrapMixin

from .models import Complaint


class RatingForm(BootstrapMixin, forms.Form):
    score = forms.TypedChoiceField(
        label=_("Score"), coerce=int,
        choices=[(n, "★" * n) for n in range(5, 0, -1)])
    comment = forms.CharField(
        label=_("Comment (optional)"), required=False, max_length=500,
        widget=forms.Textarea(attrs={"rows": 3}))


class ComplaintForm(BootstrapMixin, forms.Form):
    category = forms.ChoiceField(label=_("What is it about?"), choices=Complaint.Category.choices)
    description = forms.CharField(
        label=_("Describe the problem"), min_length=20, max_length=2000,
        widget=forms.Textarea(attrs={"rows": 5}))


class ComplaintUpdateForm(BootstrapMixin, forms.Form):
    status = forms.ChoiceField(
        label=_("New status"),
        choices=[c for c in Complaint.Status.choices if c[0] != "OPEN"])
    note = forms.CharField(
        label=_("Resolution note (needed to dismiss)"), required=False, max_length=1000,
        widget=forms.Textarea(attrs={"rows": 3}))
