"""AS와 재고 양식에서 공용 브랜드·장비를 선택할 때 쓰는 필드 설정이다."""

from django import forms
from unfold.widgets import UnfoldAdminSelectWidget

from .models import Brand, Tool


def valid_choice_id(value: str) -> bool:
    """품목·브랜드 조회 시 누락되거나 범위를 벗어난 선택값이 DB까지 전달되지 않게 한다."""
    return len(value) <= 18 and value.isascii() and value.isdecimal()


def brand_field() -> forms.ModelChoiceField:
    """AS 입고와 재고 입출고에 공통으로 쓰는 브랜드 선택란을 만든다."""
    return forms.ModelChoiceField(
        queryset=Brand.objects.all(), label="브랜드", required=False,
        empty_label="---------", widget=UnfoldAdminSelectWidget(),
    )


def configure_tool_field(form: forms.ModelForm) -> None:
    """행별 브랜드에 속한 장비만 선택할 수 있게 하고 수정·재입력 시 선택지를 복원한다."""
    field = form.fields["tool"]
    field.queryset = Tool.objects.none()
    # AS와 재고 양식 모두 기존 장비의 브랜드를 초기 선택값으로 사용한다.
    if form.instance.pk and form.instance.tool_id:
        try:
            brand = form.instance.tool.brand
        except Tool.DoesNotExist:
            pass
        else:
            form.fields["brand"].initial = brand
            field.queryset = Tool.objects.filter(brand=brand)

    # 인라인은 행 번호가 들어간 키를 사용한다. 직접 제출한 brand도 기존처럼 지원한다.
    key = "brand" if "brand" in form.data else form.add_prefix("brand")
    if key not in form.data:
        return
    try:
        brand_id = int(form.data[key])
    except (ValueError, TypeError):
        return
    field.queryset = Tool.objects.filter(brand_id=brand_id)
