"""Forms of the Telemedicina app's pages; the rules are the service's, the forms only shape the input."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy


def _choices(rows: Any) -> list[tuple[str, str]]:
    return [(str(row.sysid), row.name) for row in rows]


class SetupForm(forms.Form):
    writer_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem cuida das teleconsultas"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy(
            "Veem as salas, entregam o link ao paciente e enviam os documentos depois da chamada. Só o "
            "profissional da agenda entra como responsável pela sala."
        ),
    )
    reader_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem só acompanha"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["writer_groups"].choices = _choices(groups)
        self.fields["reader_groups"].choices = _choices(groups)
