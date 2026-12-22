"""Forms of the Convênios pages: they turn what a person types into the service's arguments.

Amounts are typed in reais ("1.234,56"); the service takes centavos.
"""

from __future__ import annotations

import re
from typing import Any

from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy

from skeleton.common.money import parse

# "1.234,56", "1234,56", "1234" and, pasted, "1234.56".
GROUPED = re.compile(r"^[0-9]{1,3}(\.[0-9]{3})+(,[0-9]{1,2})?$")
PLAIN = re.compile(r"^[0-9]+(,[0-9]{1,2})?$")
DOTTED = re.compile(r"^[0-9]+\.[0-9]{1,2}$")


def to_cents(text: str) -> int:
    """Centavos of reais typed the Brazilian way; ``ValidationError`` for anything else."""
    value = text.strip().replace(" ", "").removeprefix("R$")
    if GROUPED.match(value) or PLAIN.match(value):
        value = value.replace(".", "").replace(",", ".")
    elif not DOTTED.match(value):
        raise ValidationError("format")
    return parse(value, "BRL")


class MoneyField(forms.CharField):
    """Reais typed as text, cleaned to centavos."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        # The length is checked on the text (the cleaned value is an int): only the widget gets it.
        super().__init__(*args, **kwargs)
        self.widget.attrs["maxlength"] = "20"
        self.widget.attrs.setdefault("inputmode", "decimal")
        self.widget.attrs.setdefault("placeholder", "0,00")

    def to_python(self, value: Any) -> int | None:
        text = super().to_python(value)
        if not text:
            return None
        try:
            cents = to_cents(text)
        except ValidationError:
            raise forms.ValidationError(gettext_lazy("Use um valor como 1.234,56.")) from None
        if cents <= 0:
            raise forms.ValidationError(gettext_lazy("Use um valor maior que zero."))
        return cents


class SetupForm(forms.Form):
    writer_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem fatura os convênios"), required=False, widget=forms.CheckboxSelectMultiple
    )
    reader_groups = forms.MultipleChoiceField(
        label=gettext_lazy("Quem só consulta"), required=False, widget=forms.CheckboxSelectMultiple
    )

    def __init__(self, *args: Any, groups: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        choices = [(str(item.sysid), item.name) for item in groups]
        self.fields["writer_groups"].choices = choices
        self.fields["reader_groups"].choices = choices


class OperatorForm(forms.Form):
    name = forms.CharField(label=gettext_lazy("Nome da operadora"), max_length=120)
    ans_code = forms.CharField(
        label=gettext_lazy("Registro ANS"),
        max_length=6,
        min_length=6,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "placeholder": "000000", "autocomplete": "off"}),
    )
    cnpj = forms.CharField(
        label=gettext_lazy("CNPJ"),
        max_length=18,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
    )
    payment_days = forms.IntegerField(
        label=gettext_lazy("Prazo de pagamento (dias)"),
        min_value=0,
        max_value=180,
        initial=30,
        help_text=gettext_lazy("O vencimento da conta de cada guia, a partir da emissão."),
    )
    provider_code = forms.CharField(
        label=gettext_lazy("Código da clínica na operadora"),
        max_length=14,
        required=False,
        widget=forms.TextInput(attrs={"autocomplete": "off"}),
        help_text=gettext_lazy("O código de prestador que a operadora deu. Vazio: o lote usa o CNPJ da clínica."),
    )


class OperatorEditForm(OperatorForm):
    is_active = forms.BooleanField(label=gettext_lazy("Ativa"), required=False)


class TableForm(forms.Form):
    name = forms.CharField(label=gettext_lazy("Nome da tabela"), max_length=120)
    plan_name = forms.CharField(
        label=gettext_lazy("Plano"),
        max_length=120,
        required=False,
        help_text=gettext_lazy("Como a carteirinha do paciente escreve o plano. Vazio: vale para todos os planos."),
    )


class PriceForm(forms.Form):
    code = forms.CharField(
        label=gettext_lazy("Código TUSS"),
        max_length=8,
        min_length=8,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "placeholder": "10101012", "autocomplete": "off"}),
    )
    amount = MoneyField(label=gettext_lazy("Valor (R$)"))


class AmountForm(forms.Form):
    amount = MoneyField(label=gettext_lazy("Novo valor (R$)"))


class ProviderForm(forms.Form):
    """The clinic as the TISS batch names it (#108)."""

    name = forms.CharField(
        label=gettext_lazy("Nome da clínica"),
        max_length=70,
        help_text=gettext_lazy("Como a operadora conhece a clínica; vai na guia SP/SADT."),
    )
    cnpj = forms.CharField(
        label=gettext_lazy("CNPJ da clínica"),
        max_length=18,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
    )
    cnes = forms.CharField(
        label=gettext_lazy("CNES"),
        max_length=7,
        min_length=7,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "placeholder": "0000000", "autocomplete": "off"}),
        help_text=gettext_lazy("O código do estabelecimento no Cadastro Nacional de Estabelecimentos de Saúde."),
    )


class CbosForm(forms.Form):
    cbos = forms.ChoiceField(label=gettext_lazy("CBO-S"))

    def __init__(self, *args: Any, choices: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["cbos"].choices = [("", gettext_lazy("Escolha o CBO-S")), *choices]


class BatchForm(forms.Form):
    """A batch to build: the operator, the kind of guide, the period and the kind of care (#108)."""

    operator = forms.ChoiceField(label=gettext_lazy("Operadora"))
    kind = forms.ChoiceField(
        label=gettext_lazy("Guias"),
        choices=(("consultation", gettext_lazy("Guias de consulta")), ("sadt", gettext_lazy("Guias SP/SADT"))),
    )
    period_start = forms.DateField(
        label=gettext_lazy("De"), widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})
    )
    period_end = forms.DateField(
        label=gettext_lazy("Até"), widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})
    )
    consultation_type = forms.ChoiceField(
        label=gettext_lazy("Tipo de consulta"),
        required=False,
        help_text=gettext_lazy("Só nas guias de consulta: vale para todas as guias do lote."),
    )
    service_type = forms.ChoiceField(
        label=gettext_lazy("Tipo de atendimento"),
        required=False,
        help_text=gettext_lazy("Só nas guias SP/SADT: vale para todas as guias do lote."),
    )

    def __init__(self, *args: Any, operators: Any = (), **kwargs: Any) -> None:
        from .tiss import domains

        super().__init__(*args, **kwargs)
        self.fields["operator"].choices = [(str(item.sysid), item.name) for item in operators]
        self.fields["consultation_type"].choices = [("", "—"), *domains.CONSULTATION_TYPES]
        self.fields["service_type"].choices = [("", "—"), *domains.service_types()]


class StatementForm(forms.Form):
    """The operator's statement of account analysis, as the XML file it sent (#109)."""

    operator = forms.ChoiceField(label=gettext_lazy("Operadora"))
    file = forms.FileField(
        label=gettext_lazy("Arquivo do demonstrativo (XML)"),
        help_text=gettext_lazy("O demonstrativo de análise de conta do padrão TISS 04.03.00, até 5 MB."),
        widget=forms.ClearableFileInput(attrs={"accept": ".xml,application/xml,text/xml"}),
    )

    def __init__(self, *args: Any, operators: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["operator"].choices = [(str(item.sysid), item.name) for item in operators]


class AppealForm(forms.Form):
    text = forms.CharField(
        label=gettext_lazy("Justificativa do recurso"),
        max_length=500,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=gettext_lazy("Até 500 caracteres; envie o recurso pelo portal da operadora."),
    )


RECEIPT_METHODS = (
    ("bank_transfer", gettext_lazy("Transferência")),
    ("pix", gettext_lazy("Pix")),
    ("other", gettext_lazy("Outro")),
)


class ReceiptForm(forms.Form):
    """How the operator deposited the amounts of a statement (#110); the amounts come one per guide."""

    method = forms.ChoiceField(label=gettext_lazy("Forma do depósito"), choices=RECEIPT_METHODS)


class ReconciliationForm(forms.Form):
    start = forms.DateField(label=gettext_lazy("De"), widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    end = forms.DateField(label=gettext_lazy("Até"), widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    operator = forms.ChoiceField(label=gettext_lazy("Operadora"), required=False)

    def __init__(self, *args: Any, operators: Any = (), **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["operator"].choices = [("", gettext_lazy("Todas")), *((str(o.sysid), o.name) for o in operators)]


class WebserviceForm(forms.Form):
    """The operator's TISS webservice (#111): the address of each operation, the login and the password."""

    eligibility_url = forms.CharField(
        label=gettext_lazy("Endereço da elegibilidade"),
        max_length=300,
        help_text=gettext_lazy("O endereço https:// do pedidoElegibilidadeWS, publicado no Portal TISS da operadora."),
        widget=forms.URLInput(attrs={"autocomplete": "off", "placeholder": "https://"}),
    )
    authorization_url = forms.CharField(
        label=gettext_lazy("Endereço do pedido de autorização"),
        max_length=300,
        required=False,
        help_text=gettext_lazy("O do solicitacaoProcedimentoWS. Em branco se a operadora não oferece."),
        widget=forms.URLInput(attrs={"autocomplete": "off", "placeholder": "https://"}),
    )
    authorization_status_url = forms.CharField(
        label=gettext_lazy("Endereço da situação da autorização"),
        max_length=300,
        required=False,
        help_text=gettext_lazy("O do solicitacaoStatusAutorizacaoWS. Em branco se a operadora não oferece."),
        widget=forms.URLInput(attrs={"autocomplete": "off", "placeholder": "https://"}),
    )
    login = forms.CharField(
        label=gettext_lazy("Login do prestador"), max_length=20, widget=forms.TextInput(attrs={"autocomplete": "off"})
    )
    password = forms.CharField(
        label=gettext_lazy("Senha do prestador"),
        max_length=100,
        required=False,
        help_text=gettext_lazy("Fica cifrada e nunca é mostrada. Em branco, mantém a atual."),
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}, render_value=False),
    )
    is_active = forms.BooleanField(label=gettext_lazy("Webservice ativo"), required=False, initial=True)
