"""AS와 재고의 연동 입력란에서 브랜드별 품목 목록을 조회한다."""

from django.http import JsonResponse

from master_data.form_fields import valid_choice_id
from master_data.models import Tool


def get_tools_by_brand(request):
    """직원에게 선택한 브랜드의 장비만 모델명 순으로 반환한다."""
    brand_id = request.GET.get("brand_id", "")
    if not request.user.is_active or not request.user.is_staff or not valid_choice_id(brand_id):
        return JsonResponse({"tools": []})
    tools = Tool.objects.filter(brand_id=brand_id).order_by("model_name").values("id", "model_name")
    return JsonResponse({"tools": list(tools)})
