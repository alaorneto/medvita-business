"""Forms of the Assistente app's pages; the rules are the service's, the forms only shape the input."""

from __future__ import annotations

from django import forms
from django.utils.translation import gettext_lazy


class TermsForm(forms.Form):
    technical_director_name = forms.CharField(
        label=gettext_lazy("Diretor técnico da clínica"),
        max_length=150,
        help_text=gettext_lazy(
            "O médico que responde pela governança do uso de IA na clínica (Resolução CFM nº 2.454/2026)."
        ),
    )
    technical_director_council = forms.CharField(
        label=gettext_lazy("Registro no conselho"),
        max_length=40,
        help_text=gettext_lazy("O CRM e a UF, como CRM 123456/SP."),
    )
    accepted = forms.BooleanField(
        label=gettext_lazy("Li e aceito o termo de uso do assistente, em nome da clínica"),
        required=True,
    )
