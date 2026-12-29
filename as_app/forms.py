"""AS 일괄 입고와 단가 그룹별 부품 입력을 검증한다."""

from django import forms
from unfold.widgets import UnfoldAdminSelectWidget

from master_data.form_fields import brand_field, configure_tool_field
from master_data.models import CompanyCategory

from .models import ASTicket, Part


class ASTicketForm(forms.ModelForm):
    """ASTicket Inline용 커스텀 폼 - 브랜드 필드 추가"""

    brand = brand_field()
    no_serial_number = forms.BooleanField(
        label="시리얼 없음",
        required=False,
    )
    quantity = forms.IntegerField(
        label="개수",
        min_value=1,
        initial=1,
        required=False,
        widget=forms.NumberInput(attrs={'style': 'width: 60px;'}),
    )

    class Meta:
        """AS 입고 행에서 수정할 필드와 장비 선택 위젯을 정한다."""

        model = ASTicket
        fields = ["brand", "tool", "no_serial_number", "quantity", "serial_number"]
        widgets = {
            "tool": UnfoldAdminSelectWidget(),  # Tool 필드에도 동일 위젯 명시(일관성)
        }

    def __init__(self, *args, **kwargs):
        """브랜드별 장비 목록을 복원하고 시리얼 유무에 따른 검증을 준비한다."""
        super().__init__(*args, **kwargs)
        configure_tool_field(self)
        if "serial_number" in self.fields:
            self.fields["serial_number"].required = False

    def clean(self):
        """시리얼이 없는 장비는 수량 기준으로 등록하도록 기존의 표시값을 사용한다."""
        cleaned_data = super().clean()
        no_serial = cleaned_data.get("no_serial_number")
        serial = cleaned_data.get("serial_number")
        qty = cleaned_data.get("quantity") or 1

        if no_serial:
            # 시리얼 번호 에러 무시
            if "serial_number" in self._errors:
                del self._errors["serial_number"]
            cleaned_data["serial_number"] = "[NO-SN]"
            if not qty or qty < 1:
                self.add_error("quantity", "수량을 1 이상 입력해주세요.")
        else:
            if not serial:
                self.add_error("serial_number", "시리얼 번호를 입력하거나 '시리얼 없음'을 체크해주세요.")
        return cleaned_data


class PartForm(forms.ModelForm):
    """수리용 부품이나 공임을 입력하고 각 그룹의 기존 단가를 보여 준다."""

    class Meta:
        """품목과 적용 장비, 비고 입력란을 구성한다."""

        model = Part
        fields = [
            "brand",
            "part_type",
            "name",
            "code",
            "remarks",
            "tools",
        ]
        widgets = {
            "remarks": forms.TextInput(attrs={'class': 'vTextField', 'placeholder': '비고 입력 (선택)'}),
        }

    def __init__(self, *args, **kwargs):
        """각 단가 그룹을 조회할 때 같은 부품에 대한 DB 쿼리를 반복하지 않는다."""
        super().__init__(*args, **kwargs)
        self.categories = list(CompanyCategory.objects.order_by("name"))
        if self.instance.pk:
            prices = self.instance.group_prices.values_list("category_id", "price")
            self.initial.update({f"price_group_{category_id}": price for category_id, price in prices})
