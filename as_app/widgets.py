"""견적과 수리 기록에서 공임 및 부품을 선택하는 표를 구성한다."""

from django import forms
from django.template.loader import render_to_string


class PartsTableWidget(forms.CheckboxSelectMultiple):
    """공임을 앞에 배치하고 선택 상태, 품목 코드, 적용 단가를 함께 표시한다."""

    template_name = "as_app/widgets/parts_table.html"

    def __init__(self, parts_data=None, disabled_message=None, *args, **kwargs):
        """현재 거래처의 부품별 단가와 선택 제한 사유를 받는다."""
        super().__init__(*args, **kwargs)
        self.parts_data = parts_data or {}
        self.disabled_message = disabled_message

    def render(self, name, value, attrs=None, renderer=None):
        """일반 입력값과 HTML을 구분하도록 Django 템플릿의 자동 이스케이프를 사용한다."""
        groups = {"labor": [], "part": []}
        if not self.disabled_message:
            selected = {str(item) for item in (value or [])}
            for key, label in self.choices:
                meta = self.parts_data.get(key, {})
                price = meta.get("price")
                group = "labor" if meta.get("part_type") == "labor" else "part"
                groups[group].append({
                    "id": str(key),
                    "quantity": meta.get("quantity", 1),
                    "amount": price or 0,
                    "name": meta.get("name", label),
                    "code": meta.get("code") or "-",
                    "checked": str(key) in selected,
                    # 단가가 0원으로 설정된 경우와 누락된 경우를 구분한다.
                    "missing": price is None,
                    "price": f"{price:,}원" if price is not None else "⚠️ 단가 미설정",
                })
        return render_to_string(self.template_name, {
            "name": name,
            "disabled_message": self.disabled_message,
            "sections": [("공임", groups["labor"]), ("부품", groups["part"])],
        })

    def value_from_datadict(self, data, files, name):
        """다중 선택한 부품의 키를 제출한 순서로 읽는다."""
        return data.getlist(name) if hasattr(data, "getlist") else data.get(name, [])
