"""툴 입출고 행의 품목·실물 입력을 검사하고 신규 출고 묶음의 재고를 배정한다."""

from collections import defaultdict

from django import forms
from unfold.widgets import (
    UnfoldAdminCheckboxSelectMultiple,
    UnfoldAdminIntegerFieldWidget,
    UnfoldAdminSelectWidget,
    UnfoldAdminTextInputWidget,
    UnfoldBooleanWidget,
)

from master_data.form_fields import brand_field, configure_tool_field

from .models import Inventory, OutboundTicket


class InventoryForm(forms.ModelForm):
    """입고할 시리얼 목록이나 시리얼이 없는 장비의 수량을 입력받는다."""

    brand = brand_field()
    no_serial = forms.BooleanField(label="시리얼번호 없음", required=False, widget=UnfoldBooleanWidget())
    quantity = forms.IntegerField(
        label="수량",
        min_value=1,
        required=False,
        widget=UnfoldAdminIntegerFieldWidget(attrs={
            "style": "width: 60px; pointer-events: none; opacity: 0.5; background-color: #f3f4f6;",
            "placeholder": "1",
            "readonly": "readonly",
        }),
    )

    class Meta:
        """입고 등록 스크립트가 읽는 필드 이름과 위젯을 지정한다."""

        model = Inventory
        fields = ["brand", "tool", "no_serial", "quantity", "serial"]
        widgets = {
            "tool": UnfoldAdminSelectWidget(),
            "serial": UnfoldAdminTextInputWidget(attrs={"style": "width: 100%;"}),
        }

    def __init__(self, *args, **kwargs):
        """현재 행에 선택한 브랜드의 품목만 조회한다."""
        super().__init__(*args, **kwargs)
        configure_tool_field(self)

    def clean(self) -> dict:
        """시리얼을 정리하고 모델 바코드와 이미 입고된 장비를 구분한다."""
        data = super().clean()
        if not data.get("tool") or data.get("no_serial") or data.get("DELETE"):
            return data

        serials = Inventory.split_serials(data.get("serial"))
        if not serials:
            # 기존 무시리얼 장비는 체크박스 값이 저장되지 않으므로 빈 번호를 그대로 허용한다.
            if not self.instance._state.adding and not self.instance.serial and not data.get("serial"):
                return data
            self.add_error("serial", "시리얼 번호를 입력하거나 '시리얼번호 없음'을 체크하십시오.")
            return data

        in_stock = []
        for serial in serials:
            tool = Inventory.find_tool_by_model_barcode(serial)
            if tool:
                self.add_error("serial", f"[{serial}]은 시리얼 번호가 아니라 품목명({tool.model_name})입니다.")
                return data
            # 한 건은 모델 검증에서 처리하고 여러 건은 쉼표로 결합하기 전에 각각 검사한다.
            if len(serials) > 1:
                existing = Inventory.find_in_stock(serial)
                if existing and existing.pk != self.instance.pk:
                    in_stock.append(f"{serial}({existing.tool.model_name})")
        if in_stock:
            self.add_error("serial", f"이미 '재고' 상태인 시리얼입니다 — 출고 등록 대상: {', '.join(in_stock)}")
        else:
            data["serial"] = ", ".join(serials)
        return data


class OutboundTicketForm(forms.ModelForm):
    """선택한 품목의 재고에서 출고할 실물을 고르거나 수량을 입력받는다."""

    brand = brand_field()
    current_stock = forms.CharField(
        label="현재 재고",
        required=False,
        widget=UnfoldAdminTextInputWidget(attrs={
            "readonly": "readonly",
            "style": "width:100px; text-align:center; pointer-events: none;",
        }),
    )

    class Meta:
        """출고 등록 스크립트가 수량과 시리얼 선택을 동기화하는 필드를 지정한다."""

        model = OutboundTicket
        fields = ["brand", "tool", "current_stock", "quantity", "inventories"]
        widgets = {
            "tool": UnfoldAdminSelectWidget(),
            "inventories": UnfoldAdminCheckboxSelectMultiple(attrs={"class": "checkbox-select-multiple"}),
            "quantity": UnfoldAdminIntegerFieldWidget(attrs={"style": "width: 80px;"}),
        }

    def __init__(self, *args, **kwargs):
        """신규 등록은 재고만, 수정은 기존에 연결한 실물까지 선택지에 포함한다."""
        super().__init__(*args, **kwargs)
        configure_tool_field(self)
        field = self.fields["inventories"]
        field.required = False
        field.label_from_instance = lambda obj: obj.serial or "S/N: 없음"
        field.queryset = Inventory.objects.none()

        tool_id = self.instance.tool_id
        if self.instance.pk and tool_id:
            self.fields["tool"].initial = self.instance.tool
        key = "tool" if "tool" in self.data else self.add_prefix("tool")
        if self.data.get(key):
            try:
                tool_id = int(self.data[key])
            except (TypeError, ValueError):
                # 잘못된 품목은 양식 검증에서 안내하고 다른 장비를 보여주지 않는다.
                return
        if tool_id:
            stock = Inventory.objects.filter(tool_id=tool_id, status="재고")
            if self.instance.pk:
                stock = stock | self.instance.inventories.all()
            field.queryset = stock.distinct()

    def clean(self) -> dict:
        """실물을 직접 지정하지 않은 행에서 품목의 총 재고를 넘는 수량을 거른다."""
        data = super().clean()
        tool = data.get("tool")
        if tool and not data.get("inventories") and not data.get("DELETE"):
            quantity = data.get("quantity") or 1
            current_stock = Inventory.objects.filter(tool=tool, status="재고").count()
            if self.instance.pk:
                current_stock += self.instance.inventories.count()
            if quantity > current_stock:
                self.add_error("quantity", f"입력한 수량({quantity}개)이 현재 재고({current_stock}개)보다 많습니다.")
        return data


class OutboundTicketFormSet(forms.BaseInlineFormSet):
    """신규 출고의 모든 행이 서로 다른 재고를 사용하도록 저장 전에 배정한다."""

    def clean(self) -> None:
        """품목별로 직접 선택한 장비를 먼저 확보하고 남은 재고를 입고일 순으로 배정한다."""
        super().clean()
        # 기존 묶음의 수정 화면에는 이미 출고된 장비가 포함되므로 신규 등록에만 적용한다.
        if not self.instance._state.adding or any(self.errors):
            return

        selected = defaultdict(set)
        automatic = defaultdict(list)
        for form in self.forms:
            data = form.cleaned_data
            if not data or data.get("DELETE"):
                continue
            tool_id = data["tool"].pk
            ids = {item.pk for item in data["inventories"]}
            if not ids:
                if data["quantity"] < 1:
                    raise forms.ValidationError("출고 수량은 1개 이상이어야 합니다.")
                automatic[tool_id].append(form)
            elif ids & selected[tool_id]:
                raise forms.ValidationError("같은 장비를 여러 행에 중복 선택했습니다.")
            else:
                selected[tool_id].update(ids)

        # 관리자 등록 요청의 트랜잭션 안에서 항상 같은 순서로 잠그고 최신 재고를 확인한다.
        for tool_id in sorted(selected.keys() | automatic.keys()):
            reserved = selected[tool_id]
            stock = (
                Inventory.objects.select_for_update()
                .filter(tool_id=tool_id, status="재고")
                .order_by("date", "pk")
                .values_list("pk", flat=True)
            )
            # 한 가지 방식만 쓰는 품목은 요청한 장비나 수량만 잠근다.
            if not automatic[tool_id]:
                stock = stock.filter(pk__in=reserved)
            elif not reserved:
                stock = stock[:sum(form.cleaned_data["quantity"] for form in automatic[tool_id])]
            stock_ids = list(stock)
            if not reserved.issubset(stock_ids):
                raise forms.ValidationError("선택한 장비의 재고가 변경되었습니다. 다시 선택해 주세요.")

            # 직접 지정한 행이 아래에 있더라도 앞 행의 선입선출 대상에서 제외한다.
            available = [pk for pk in stock_ids if pk not in reserved]
            offset = 0
            for form in automatic[tool_id]:
                end = offset + form.cleaned_data["quantity"]
                if end > len(available):
                    raise forms.ValidationError(
                        f"{form.cleaned_data['tool']} 품목에 자동 배정할 재고가 부족합니다."
                    )
                # 폼 저장 시 직접 선택과 동일한 다대다 연결로 기록해 재조회·재배정을 막는다.
                form.cleaned_data["inventories"] = available[offset:end]
                offset = end
