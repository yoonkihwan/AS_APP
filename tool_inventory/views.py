"""출고 등록의 장비 선택란에서 현행 재고만 조회한다."""

from django.contrib.admin.views.decorators import staff_member_required
from django.http import JsonResponse

from master_data.form_fields import valid_choice_id

from .models import Inventory


@staff_member_required
def get_inventory_by_tool(request):
    """로그인한 직원에게 선택한 품목의 출고 가능한 시리얼 목록을 반환한다."""
    tool_id = request.GET.get("tool_id", "")
    if not valid_choice_id(tool_id):
        return JsonResponse({"inventory": []})

    items = Inventory.objects.filter(tool_id=tool_id, status="재고").values("id", "serial")
    return JsonResponse({"inventory": list(items)})
