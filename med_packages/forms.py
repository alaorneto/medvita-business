"""Forms of the Pacotes pages: they turn what a person types into the service's arguments.

Amounts are typed in reais ("1.234,56"); the service takes centavos.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from django import forms
from django.utils.translation import gettext, gettext_lazy, ngettext

from applications.med_patients.service_api import PatientChoiceField
from skeleton.web.form_widgets import ChoiceCards

from .models import Product
from .templatetags.med_packages_format import reais

QUOTE_ROWS = 6
OPEN_ROWS = 3


def to_cents(value: str) -> int | None:
    text = (value or "").strip().replace(".", "").replace(",", ".")
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise forms.ValidationError(gettext_lazy("Use um valor como 1.234,56.")) from None
    if number < 0:
        raise forms.ValidationError(gettext_lazy("Use um valor positivo."))
    return int((number * 100).quantize(Decimal("1")))


class MoneyField(forms.CharField):
    """Reais typed as text, cleaned to centavos; the length is checked on the text."""

    def __init__(self, *args: Any, max_length: int = 20, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.widget.attrs["maxlength"] = str(max_length)
        self.widget.attrs.setdefault("inputmode", "decimal")

    def to_python(self, value: Any) -> int | None:
        return to_cents(super().to_python(value))


def _date_field(label: Any, *, required: bool = True) -> forms.DateField:
    return forms.DateField(
        label=label, required=required, widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
    )


class SetupForm(forms.Form):
    writer_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem vende e cuida dos pacotes"), required=False, widget=forms.CheckboxSelectMultiple
    )
    reader_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem só consulta"), required=False, widget=forms.CheckboxSelectMultiple
    )

    sections = ((gettext_lazy("Acesso"), (("writer_groups", 6), ("reader_groups", 6))),)

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        choices = [(str(item.sysid), item.name) for item in groups]
        self.fields["writer_groups"].choices = choices
        self.fields["reader_groups"].choices = choices


class PatientPickForm(forms.Form):
    """The patient of a sale or of a quote (#231), sent by ``GET``: only the ``sysid`` goes in the address.

    The search is the one of the patients app: the term goes by ``POST`` and never into the URL.
    """

    def __init__(self, *args: Any, organization_id: Any, actor: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["patient"] = PatientChoiceField(
            organization_id=organization_id,
            actor=actor,
            help_text=gettext_lazy("Digite o nome, o CPF, o código ou o telefone e escolha na lista."),
        )


class ProductForm(forms.Form):
    kind = forms.ChoiceField(
        label=gettext_lazy("Tipo"),
        choices=Product.Kind.choices,
        widget=ChoiceCards(
            descriptions={
                Product.Kind.PACKAGE.value: gettext_lazy("Quantidade fixa de sessões, com validade."),
                Product.Kind.PLAN.value: gettext_lazy("Cobrado a cada ciclo, até cancelar."),
            }
        ),
    )
    name = forms.CharField(label=gettext_lazy("Nome"), max_length=120)
    code = forms.CharField(
        label=gettext_lazy("Código na conta"),
        max_length=40,
        required=False,
        help_text=gettext_lazy("Se a conta o pede."),
    )
    amount = MoneyField(
        label=gettext_lazy("Valor"), max_length=20, help_text=gettext_lazy("Do pacote inteiro, ou de cada ciclo.")
    )
    sessions = forms.IntegerField(label=gettext_lazy("Sessões"), min_value=1, max_value=200, required=False)
    validity_days = forms.IntegerField(
        label=gettext_lazy("Validade (dias)"),
        min_value=0,
        max_value=1095,
        required=False,
        help_text=gettext_lazy("Vazio: sem validade."),
    )
    appointment_type = forms.ChoiceField(label=gettext_lazy("Só para o tipo de consulta"), required=False)
    interval_months = forms.IntegerField(
        label=gettext_lazy("Meses de cada ciclo"), min_value=1, max_value=12, required=False
    )

    sections = (
        (gettext_lazy("O que vender"), ("kind", ("name", 8), ("code", 4), ("amount", 4))),
        (
            gettext_lazy("Sessões"),
            (("sessions", 4), ("validity_days", 4), ("appointment_type", 12)),
            {"show_when": "kind=package"},
        ),
        (gettext_lazy("Ciclo"), (("interval_months", 4),), {"show_when": "kind=plan"}),
    )

    def __init__(self, *args: Any, kinds: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["appointment_type"].choices = [("", gettext_lazy("Qualquer"))] + [
            (str(item.sysid), item.name) for item in kinds
        ]


MAX_CARDS = 6


class SellForm(forms.Form):
    """The package to sell: each option says what the patient takes (sessions, until when and for how much)."""

    product = forms.ChoiceField(label=gettext_lazy("Pacote"))

    def __init__(self, *args: Any, products: Any = (), today: date, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        details = {str(item.sysid): self.detail(item, today) for item in products}
        field = self.fields["product"]
        if len(products) <= MAX_CARDS:
            field.widget = ChoiceCards(descriptions=details)
            field.choices = [(str(item.sysid), item.name) for item in products]
        else:
            field.choices = [("", gettext_lazy("Escolha o pacote"))] + [
                (str(item.sysid), f"{item.name} · {details[str(item.sysid)]}") for item in products
            ]

    @staticmethod
    def detail(item: Any, today: date) -> str:
        sessions = ngettext("%(count)d sessão", "%(count)d sessões", item.sessions) % {"count": item.sessions}
        until = gettext("sem validade")
        if item.validity_days:
            day = today + timedelta(days=item.validity_days)
            until = gettext("vale até %(day)s") % {"day": day.strftime("%d/%m/%Y")}
        return f"{sessions} · {until} · {reais(item.amount)}"


class JoinForm(forms.Form):
    product = forms.ChoiceField(label=gettext_lazy("Plano"))
    starts_on = _date_field(gettext_lazy("Início"))
    sections = (("", (("product", 8), ("starts_on", 4))),)

    def __init__(self, *args: Any, products: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["product"].choices = [(str(item.sysid), f"{item.name} · {reais(item.amount)}") for item in products]


class QuoteForm(forms.Form):
    valid_until = _date_field(gettext_lazy("Válido até"))
    note = forms.CharField(label=gettext_lazy("Observação"), max_length=300, required=False)

    def __init__(self, *args: Any, prices: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        choices = [("", "—")] + [(str(item.sysid), f"{item.code} · {item.description}") for item in prices]
        for index in range(QUOTE_ROWS):
            self.fields[f"price_{index}"] = forms.ChoiceField(
                label=gettext_lazy("Item da tabela"), choices=choices, required=False
            )
            self.fields[f"description_{index}"] = forms.CharField(
                label=gettext_lazy("Ou descrição livre"), max_length=200, required=False
            )
            self.fields[f"unit_{index}"] = MoneyField(label=gettext_lazy("Valor livre"), max_length=20, required=False)
            self.fields[f"quantity_{index}"] = forms.IntegerField(
                label=gettext_lazy("Quantidade"), min_value=1, max_value=999, required=False
            )
            self.fields[f"discount_{index}"] = MoneyField(label=gettext_lazy("Desconto"), max_length=20, required=False)

    @property
    def sections(self) -> tuple[Any, ...]:
        """One group per line; the ones after the third start closed, and open when they have an error."""
        lines = []
        for index in range(QUOTE_ROWS):
            fields = (
                (f"price_{index}", 6),
                (f"description_{index}", 6),
                (f"unit_{index}", 4),
                (f"quantity_{index}", 4),
                (f"discount_{index}", 4),
            )
            title = gettext("Item %(number)d") % {"number": index + 1}
            lines.append((title, fields, {"collapsed": True}) if index >= OPEN_ROWS else (title, fields))
        return (*lines, (gettext("Validade"), (("valid_until", 4), ("note", 8))))

    def lines(self) -> list[dict[str, Any]]:
        found = []
        for index in range(QUOTE_ROWS):
            price = self.cleaned_data.get(f"price_{index}")
            description = self.cleaned_data.get(f"description_{index}")
            if not price and not description:
                continue
            found.append(
                {
                    "price": price,
                    "description": description or "",
                    "unit": self.cleaned_data.get(f"unit_{index}"),
                    "quantity": self.cleaned_data.get(f"quantity_{index}") or 1,
                    "discount": self.cleaned_data.get(f"discount_{index}") or 0,
                }
            )
        return found


class ApproveForm(forms.Form):
    approval_via = forms.CharField(
        label=gettext_lazy("Como o paciente aprovou"),
        max_length=120,
        help_text=gettext_lazy("Por exemplo: na recepção, por telefone, por mensagem."),
    )
