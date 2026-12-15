"""Forms of the Digital signature pages; the service validates again and has the last word."""

from __future__ import annotations

from typing import Any

from django import forms
from django.utils.translation import gettext_lazy

from skeleton.web.form_widgets import SecretInput

MAX_PFX_BYTES = 64 * 1024


class SetupForm(forms.Form):
    reader_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem assina com o próprio certificado em nuvem"),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text=gettext_lazy(
            "Cada pessoa desses grupos liga a própria conta no provedor e só ela usa o próprio certificado."
        ),
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["reader_groups"].choices = [(str(group.sysid), group.name) for group in groups]


class CompanyCertificateForm(forms.Form):
    pfx = forms.FileField(
        label=gettext_lazy("Arquivo do certificado (.pfx ou .p12)"),
        help_text=gettext_lazy("O A1 de pessoa jurídica (e-CNPJ) da clínica. O arquivo não fica guardado."),
        widget=forms.ClearableFileInput(attrs={"accept": ".pfx,.p12,application/x-pkcs12"}),
    )
    password = forms.CharField(
        label=gettext_lazy("Senha do certificado"),
        max_length=200,
        strip=False,
        help_text=gettext_lazy("Usada só para abrir o arquivo agora. A senha nunca é guardada."),
        widget=SecretInput(),
    )

    def clean_pfx(self) -> bytes:
        upload = self.cleaned_data["pfx"]
        if upload.size > MAX_PFX_BYTES:
            raise forms.ValidationError(gettext_lazy("O arquivo passa de 64 KB: não é um certificado A1."))
        return upload.read()


class LinkAccountForm(forms.Form):
    provider = forms.ChoiceField(label=gettext_lazy("Provedor do certificado em nuvem"))

    def __init__(self, *args: Any, providers: tuple[tuple[str, str], ...] = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["provider"].choices = list(providers)


LIFETIMES = tuple((hours * 3600, f"{hours} h") for hours in (1, 2, 4, 8, 12))


class AuthorizeForm(forms.Form):
    lifetime = forms.TypedChoiceField(
        label=gettext_lazy("Por quanto tempo"),
        choices=LIFETIMES,
        coerce=int,
        initial=8 * 3600,
        help_text=gettext_lazy("No máximo 12 horas. Depois disso, o provedor pede a autorização de novo."),
    )
