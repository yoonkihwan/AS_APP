"""툴 입고와 출고 등록 화면의 인라인 양식, 저장 결과와 스캔 진입을 연결한다."""

from django.contrib import messages
from django.http import HttpRequest, HttpResponseRedirect
from django.utils import timezone
from unfold.admin import ModelAdmin, TabularInline

from as_project.admin_mixins import NoRelatedButtonsMixin, hide_related_buttons
from tool_inventory import barcode, operations
from tool_inventory.forms import InventoryForm, OutboundTicketForm, OutboundTicketFormSet
from tool_inventory.models import Inventory, OutboundTicket


class BatchAdmin(ModelAdmin):
    """작업대에서 반복 등록에 사용하는 입출고 묶음 화면이다."""

    list_per_page = 20

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):
        """스캔용 스크립트가 갱신되도록 시각을 넘기고 불필요한 저장 버튼을 숨긴다."""
        context.update(
            show_save_and_add_another=False,
            show_save_and_continue=False,
            cache_bust=str(int(timezone.now().timestamp())),
        )
        return super().render_change_form(request, context, add, change, form_url, obj)


class InventoryInline(TabularInline):
    """한 입고처의 여러 품목과 실물 시리얼·수량을 입력한다."""

    model = Inventory
    fk_name = "batch"
    form = InventoryForm
    fields = ["brand", "tool", "no_serial", "quantity", "serial"]
    verbose_name = verbose_name_plural = "입고등록 티켓"
    extra = 0
    min_num = 1

    def get_formset(self, request, obj=None, **kwargs):
        """연속 스캔을 가리는 관계 버튼·브라우저 자동완성을 끈다."""
        formset = super().get_formset(request, obj, **kwargs)
        fields = formset.form.base_fields
        hide_related_buttons(fields)
        for field in fields.values():
            field.widget.attrs["autocomplete"] = "off"
        if "serial" in fields:
            fields["serial"].label = "시리얼 번호 (쉼표로 구분 시 다건 등록)"
        return formset


class ReceiptRejected(Exception):
    """입고 묶음과 실물 행의 저장을 함께 취소하고 작업자에게 사유를 알린다."""


class InventoryBatchAdmin(NoRelatedButtonsMixin, BatchAdmin):
    """입고 묶음을 등록하고 같은 화면에서 다음 작업을 받을 수 있게 한다."""

    fields = ["inbound_date", "supplier"]
    list_display = ["inbound_date", "supplier", "created_at"]
    list_filter = ["inbound_date", "supplier"]
    search_fields = ["supplier__name"]
    autocomplete_fields = ["supplier"]
    date_hierarchy = "inbound_date"
    inlines = [InventoryInline]

    class Media:
        """입고 인라인의 정렬과 버튼 표시를 조정한다."""

        css = {"all": ("as_app/css/inline_fix.css", "as_app/css/hide_fab.css")}

    def add_view(self, request, form_url="", extra_context=None):
        """Windows 에이전트가 연 주소는 로그인 후에만 입고·출고로 분기한다."""
        target = barcode.scan_redirect(request)
        if target is not None:
            return target
        return super().add_view(request, form_url, extra_context)

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        """관리자 POST 트랜잭션이 묶음 수정과 행 삭제까지 되돌린 뒤 경고를 표시한다."""
        try:
            return super().changeform_view(request, object_id, form_url, extra_context)
        except ReceiptRejected as error:
            messages.error(request, str(error))
            return HttpResponseRedirect(request.path)

    def response_add(self, request, obj, post_url_continue=None):
        """입고 완료를 안내하고 다음 입고 화면으로 돌아간다."""
        messages.success(request, f"입고 등록이 완료되었습니다. ({obj})")
        return HttpResponseRedirect(request.path)

    def response_change(self, request, obj):
        """수정 완료를 안내하고 같은 묶음 화면으로 돌아간다."""
        messages.success(request, f"입고 정보가 수정되었습니다. ({obj})")
        return HttpResponseRedirect(request.path)

    def save_formset(self, request: HttpRequest, form, formset, change: bool) -> None:
        """인라인 입력을 실물 단위로 나누고 중복 시리얼을 검사한 뒤 일괄 저장한다."""
        instances = formset.save(commit=False)
        # 수정 시 삭제를 명시한 기존 장비는 새로 등록할 장비의 중복 검사에서 제외한다.
        for item in formset.deleted_objects:
            item.delete()
        items = operations.expand_receipt(formset)
        if not change and not items:
            raise ReceiptRejected("입고할 장비를 하나 이상 입력해 주세요.")
        operations.lock_receipt_serials(items)
        duplicates = operations.receipt_duplicates(items)
        if duplicates:
            raise ReceiptRejected(
                "❌ 입고 등록 실패 (저장 취소): 이미 '재고' 상태이거나 중복된 시리얼 번호가 "
                f"포함되어 있어 저장을 취소하였습니다 — {', '.join(duplicates)}",
            )

        operations.save_receipt(formset, items)
        if len(items) > len(instances):
            messages.info(request, f"시리얼번호 분리로 총 {len(items)}건의 툴장비가 정상 등록되었습니다.")


class OutboundTicketInline(TabularInline):
    """출고 품목을 입력받고 신규 묶음 전체의 재고 배정을 검증한다."""

    model = OutboundTicket
    fk_name = "batch"
    form = OutboundTicketForm
    formset = OutboundTicketFormSet
    fields = ["brand", "tool", "current_stock", "quantity", "inventories", "usage_process"]
    verbose_name = verbose_name_plural = "출고등록 티켓"
    extra = 0
    min_num = 1


class OutboundBatchAdmin(BatchAdmin):
    """출고처·출고일과 실물 재고를 묶어 출고 등록한다."""

    fields = ["release_date", "release_company"]
    list_display = ["release_date", "release_company", "created_at"]
    list_filter = ["release_date", "release_company"]
    search_fields = ["release_company__name"]
    autocomplete_fields = ["release_company"]
    inlines = [OutboundTicketInline]

    class Media:
        """출고 시 수량 입력과 시리얼 다중 선택 서식을 지정한다."""

        css = {"all": ("as_app/css/inline_fix.css", "as_app/css/hide_fab.css", "as_app/css/outbound_form.css")}

    def get_model_perms(self, request) -> dict:
        """앱 목록에서는 숨기고 출고 등록 전용 링크를 유지한다."""
        return {}

    def save_formset(self, request: HttpRequest, form, formset, change: bool) -> None:
        """검증한 실물 연결을 먼저 저장하고 실제로 출고할 장비에만 상태를 반영한다."""
        super().save_formset(request, form, formset, change)
        for inline in formset.forms:
            if not inline.cleaned_data or inline.cleaned_data.get("DELETE"):
                continue
            already_released = operations.release_ticket(inline.instance)
            if already_released:
                messages.warning(
                    request,
                    "⚠️ 이미 출고 처리된 재고는 중복 출고에서 제외되었습니다: "
                    f"{', '.join(already_released)}",
                )
