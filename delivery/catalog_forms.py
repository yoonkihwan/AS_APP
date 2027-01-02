"""공용 거래처·납품 품목과 단가 변경 요청의 사용자 입력을 검사한다."""

import re

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from master_data.models import Company, OutsourceCompany

from .catalog_models import Item, Supplier


class CustomerForm(forms.ModelForm):
    """매출처의 기존 단가 그룹과 AS 설정은 건드리지 않고 신규 매출처를 등록한다."""

    class Meta:
        """기존 업체관리의 필수 항목과 견적서용 상호를 그대로 쓴다."""

        model = Company
        fields = ("name", "estimate_company_name", "business_number", "representative", "address")
        widgets = {"address": forms.Textarea(attrs={"rows": 2})}
        help_texts = {"estimate_company_name": "납품 견적을 작성하려면 문서에 표시할 상호가 필요합니다."}

    def clean(self) -> dict:
        """상호가 같다는 이유만으로 병합하지 않고 등록번호까지 같은 중복 입력을 막는다."""
        values = super().clean()
        if values.get("name") and values.get("business_number"):
            if Company.objects.filter(
                name=values["name"], business_number=values["business_number"],
            ).exists():
                raise ValidationError("같은 업체명과 사업자등록번호가 있습니다. 매출처 목록을 확인하세요.")
        return values


class SupplierForm(forms.ModelForm):
    """발주용 부가정보와 기존 의뢰업체 연결 또는 새 업체 등록 중 한 가지를 받는다."""

    company = forms.ModelChoiceField(
        label="기존 의뢰업체·입고업체", required=False, queryset=OutsourceCompany.objects.none(),
        empty_label="선택 안 함 · 새 업체 등록",
    )
    new_name = forms.CharField(label="신규 업체명", max_length=200, required=False)

    class Meta:
        """기존 의뢰업체 필드는 수정하지 않는다."""

        model = Supplier
        fields = ("company", "new_name", "order_name", "contact", "phone", "email", "terms", "show_price")
        help_texts = {"order_name": "비워 두면 기존 업체명을 사용합니다."}

    def __init__(self, *args, **kwargs):
        """수정 시에는 기존 업체와의 연결을 바꿀 수 없도록 한다."""
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            del self.fields["company"], self.fields["new_name"]
        else:
            self.fields["company"].queryset = OutsourceCompany.objects.filter(delivery_supplier=None)

    def clean(self) -> dict:
        """기존 거래처 자동 병합을 막고 사용자가 명시한 한 곳에만 연결한다."""
        values = super().clean()
        if self.instance.pk:
            return values
        name = values.get("new_name")
        if bool(name) == bool(values.get("company")):
            raise ValidationError("기존 업체 선택과 신규 업체명 입력 중 한 가지만 해주세요.")
        if name and OutsourceCompany.objects.filter(name=name).exists():
            self.add_error("new_name", "이미 존재하는 업체입니다. 기존 업체를 선택하거나 매입처를 확인하세요.")
        return values


class ItemForm(forms.ModelForm):
    """납품용 공용 품목을 코드 기준으로 등록한다."""

    class Meta:
        """업체마다 다른 공급사 품번은 별도 단가표에서 관리한다."""

        model = Item
        fields = ("name", "code", "spec", "unit")
        help_texts = {"unit": "예시 EA, SET. 단위가 다른 제품은 서로 다른 코드로 등록하세요."}

    def clean_code(self) -> str:
        """영문 코드의 대소문자 차이로 같은 품목을 중복 생성하지 않게 한다."""
        return self.cleaned_data["code"].upper()


class AmountField(forms.IntegerField):
    """정수 및 올바른 천 단위 구분만 허용해 잘못 붙여넣은 가격을 검출한다."""

    def __init__(self, **kwargs):
        """0원은 허용하며 공란을 0으로 변환하지 않는다."""
        super().__init__(
            min_value=0, max_value=9223372036854775807, label="단가(원)",
            widget=forms.TextInput(attrs={"inputmode": "numeric"}), **kwargs,
        )

    def to_python(self, value):
        """쉼표의 위치를 검증한 뒤 정수 금액을 반환한다."""
        if value not in self.empty_values:
            value = str(value).strip()
            if len(value) > 25 or not re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+", value):
                raise ValidationError("0 이상의 정수 금액을 입력하세요.")
            value = value.replace(",", "")
        return super().to_python(value)


class InitialPriceForm(forms.Form):
    """새 단가를 추가할 때 적용일과 근거를 여러 행에 함께 적용한다."""

    effective_on = forms.DateField(
        label="적용 시작일", initial=timezone.localdate,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    reason = forms.CharField(label="단가 근거", max_length=300, required=False)


class ChangePriceForm(InitialPriceForm):
    """단가 또는 공급사 품번 변경, 사용 중지에는 사유를 남긴다."""

    version = forms.IntegerField(widget=forms.HiddenInput)
    amount = AmountField()
    original_amount = AmountField(required=False)
    supplier_code = forms.CharField(label="공급사 품번", max_length=100, required=False)
    reason = forms.CharField(label="변경 사유", max_length=300)

    def __init__(self, *args, sales: bool, stop: bool, **kwargs):
        """매출처에는 공급사 품번을, 중지 요청에는 신규 단가를 받지 않는다."""
        super().__init__(*args, **kwargs)
        if sales or stop:
            del self.fields["supplier_code"]
        if stop:
            del self.fields["amount"]
        if stop or not sales:
            del self.fields["original_amount"]
        else:
            self.fields["amount"].label = "최종 판매단가(원)"
            self.fields["original_amount"].label = "견적서용 네고 전 단가(선택)"


class PasteForm(InitialPriceForm):
    """탭으로 구분된 네 열을 미리 확인하고 선택 행만 추가한다."""

    sheet = forms.CharField(
        label="엑셀 붙여넣기", max_length=100000, strip=False,
        widget=forms.Textarea(attrs={
            "rows": 6, "placeholder": "품목코드    품목명    단위    판매단가",
        }),
    )

    def clean_sheet(self) -> str:
        """한 번에 다룰 행 수를 제한하여 선택란이 Django 요청 필드 제한을 넘지 않게 한다."""
        text = self.cleaned_data["sheet"]
        if len(text.splitlines()) > 500:
            raise ValidationError("한 번에 500행까지 붙여넣을 수 있습니다.")
        return text
