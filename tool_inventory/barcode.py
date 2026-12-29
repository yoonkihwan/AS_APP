"""재고 등록 화면과 기존 Windows 에이전트의 바코드 조회 및 이동을 처리한다."""

from django.http import HttpResponseRedirect, JsonResponse
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from master_data.form_fields import valid_choice_id
from master_data.models import Tool

from .models import Inventory


def _is_worker(request):
    """로그인한 활성 작업자만 재고 상태와 품목을 확인할 수 있다."""
    return request.user.is_active and request.user.is_staff


@never_cache
@require_GET
def lookup(request):
    """등록 폼과 대시보드가 사용할 품목 또는 시리얼 상태를 반환한다."""
    if not _is_worker(request):
        # 기존 EXE는 HTTP 오류를 출고로 해석한다. 로그인 쿠키가 없는 EXE에는
        # 어떤 입력에도 동일한 응답을 주고, 로그인 후 등록 화면에서 분기한다.
        # User-Agent는 권한의 근거가 아니며 이 분기에서는 DB를 조회하지 않는다.
        if request.headers.get("User-Agent") == "BarcodeAgent":
            return JsonResponse({"success": False, "requires_login": True})
        return JsonResponse({"success": False}, status=403)

    serial = Inventory.normalize_serial(request.GET.get("serial"))
    if not serial:
        return JsonResponse({"success": False, "message": "시리얼 번호가 비어있습니다."}, status=400)

    model = Inventory.find_tool_by_model_barcode(serial)
    if model:
        return JsonResponse({
            "success": True, "found": False, "is_tool_model": True,
            "brand_id": model.brand_id, "tool_id": model.pk, "tool_name": model.model_name,
        })

    # 구 이력은 과거 기록으로만 표시한다. 실제 출고 가능 여부는 현행 재고에서 판단한다.
    stock = Inventory.find_in_stock(serial)
    item = stock or (
        Inventory.all_objects.filter(serial__iexact=serial)
        .select_related("tool").order_by("-date").first()
    )
    if item is None:
        return JsonResponse({"success": True, "found": False, "serial": serial})
    return JsonResponse({
        "success": True, "found": True, "is_stock": stock is not None,
        "status": "구 이력" if item.is_legacy else item.status,
        "serial": item.serial, "tool_id": item.tool_id, "tool_name": item.tool.model_name,
        "brand_id": item.tool.brand_id,
    })


@never_cache
@require_GET
def tool_info(request):
    """두 부분으로 된 품목 코드에 필요한 브랜드 정보를 조회한다."""
    if not _is_worker(request):
        return JsonResponse({"success": False}, status=403)
    tool_id = request.GET.get("tool_id", "")
    if not valid_choice_id(tool_id):
        return JsonResponse({"success": False, "message": "잘못된 품목 ID입니다."}, status=400)
    tool = Tool.objects.select_related("brand").filter(pk=tool_id).first()
    if not tool:
        return JsonResponse({"success": False, "message": "존재하지 않는 툴입니다."}, status=404)
    return JsonResponse({
        "success": True, "tool_id": tool.id, "tool_name": tool.model_name,
        "brand_id": tool.brand_id, "brand_name": tool.brand.name,
    })


def scan_redirect(request):
    """직원 브라우저에서 EXE가 넘긴 시리얼을 확인하고 등록할 양식을 결정한다."""
    if request.method != "GET" or not _is_worker(request) or request.GET.get("initial_master"):
        return None
    serial = Inventory.normalize_serial(request.GET.get("serial"))
    if not serial:
        return None
    model = Inventory.find_tool_by_model_barcode(serial)
    if model:
        return HttpResponseRedirect(reverse(
            "tool_admin:tool_inventory_inventorybatch_add",
            query={"initial_master": f"TOOL-{model.brand_id}-{model.pk}"},
        ))
    if Inventory.find_in_stock(serial):
        return HttpResponseRedirect(reverse(
            "tool_admin:tool_inventory_outboundbatch_add", query={"serial": serial},
        ))
    # 미등록 또는 재입고 대상이면 현재 입고 양식의 연속 스캔 처리를 사용한다.
    return None
