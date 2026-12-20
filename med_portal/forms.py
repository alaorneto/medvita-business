"""Forms of the portal's pages; the service validates again and has the last word."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy


class SetupForm(forms.Form):
    writer_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem convida pacientes e revoga o acesso ao portal"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy("Só convida quem também altera o cadastro do paciente."),
    )
    reader_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem só vê se o paciente tem acesso ao portal"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        choices = [(str(group.sysid), group.name) for group in groups]
        self.fields["writer_groups"].choices = choices
        self.fields["reader_groups"].choices = choices
