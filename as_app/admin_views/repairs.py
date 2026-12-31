"""새 견적등록과 기존 수리·보류 화면의 장비별 부품 편집 동작을 공유한다."""

from django import forms
from django.contrib import admin, messages
from django.http import HttpResponseRedirect
from django.urls import reverse
from django.utils.html import format_html
from unfold.admin import ModelAdmin

from as_project.admin_mixins import CustomTitleMixin, NoRelatedButtonsMixin

from ..models import ASTicket, Part
from ..widgets import PartsTableWidget
from .common import CompositeDisplayMixin, StatusBadgeMixin, ticket_button
from .protection import TicketChangeProtection
from .pricing import available_parts, estimate_price, preset_context, save_repair_cost, widget_parts


class RepairTicketForm(forms.ModelForm):
    """수리 티켓의 사용 부품을 선택하고 업체별 가격 적용 조건을 검사한다."""

    selected_parts = forms.ModelMultipleChoiceField(
        queryset=Part.objects.none(),
        required=False,
        label="사용 부품/공임",
        help_text="사용한 부품/공임을 체크하세요. 저장 시 자동으로 단가가 기록되며 비용이 계산됩니다.",
    )

    class Meta:
        """입고 티켓과 각 화면에서 노출할 필드를 연결한다."""

        model = ASTicket
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        """기존 수리에서 사용한 항목을 선택한 상태로 연다."""
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields["selected_parts"].initial = self.instance.used_parts.all()
            if "status" in self.fields and self.instance.status == ASTicket.Status.OUTSOURCED:
                self.initial["status"] = ASTicket.Status.ESTIMATE_DONE

    def clean(self):
        """업체에 단가 그룹이 없으면 금액 계산을 할 수 없으므로 저장을 막는다."""
        data = super().clean()
        company = data.get("company") or getattr(self.instance, "company", None)
        if not company or not company.price_group:
            error = format_html(
                "⚠️ <strong>[{}]</strong>에 단가 그룹이 설정되어 있지 않아 수리 기록을 저장할 수 없습니다. "
                "업체관리에서 단가 그룹을 먼저 지정해주세요.",
                company.name if company else "업체",
            )
            self.add_error(None, error)
            self.add_error("selected_parts", error)
        # 이전 양식은 수량을 보내지 않으므로 기존 수량을 보존하고 최초 선택은 1개로 본다.
        self.quantities = {}
        total = 0
        for part in data.get("selected_parts") or []:
            item = self.fields["selected_parts"].widget.parts_data.get(part.pk, {})
            value = self.data.get(f"part_qty_{part.pk}", item.get("quantity", 1))
            try:
                quantity = forms.IntegerField(min_value=1, max_value=99999).clean(value)
            except forms.ValidationError:
                self.add_error("selected_parts", f"{part.name} 수량은 1~99,999의 정수로 입력하세요.")
                continue
            self.quantities[part.pk] = quantity
            total += (item.get("price") or 0) * quantity
        if estimate_price(total) * 11 // 10 > 2_147_483_647 and not data.get("is_free"):
            self.add_error("selected_parts", "수리 비용이 저장 가능한 범위를 넘었습니다. 수량을 확인하세요.")
        return data


class RepairEditor(
    TicketChangeProtection, CompositeDisplayMixin, StatusBadgeMixin, CustomTitleMixin, NoRelatedButtonsMixin, ModelAdmin
):
    """등록된 티켓의 부품과 수리비만 수정한다. 상태 전환은 각 화면에서 결정한다."""

    list_display_links = None
    search_fields = ["serial_number", "company__name", "tool__model_name"]
    list_per_page = 30
    actions = None
    readonly_fields = ["inbound_date", "company", "tool", "serial_number"]
    editable_statuses = (ASTicket.Status.INBOUND, ASTicket.Status.OUTSOURCED)
    record_name = "수리"
    saved_label = "수리 정보가 저장되었습니다."
    columns = ["display_status", "inbound_date", "display_company_info", "display_tool_info"]
    inbound_group = ("입고 정보", {"fields": tuple(readonly_fields)})
    parts_fields = ("is_free", "selected_parts", "repair_content")

    class Media:
        """세 편집 화면에서 동일한 부품 표와 스타일을 사용한다."""

        css = {
            "all": (
                "as_app/css/inline_fix.css",
                "as_app/css/hide_fab.css",
                "as_app/css/status_badge.css",
                "as_app/css/parts_table.css",
                "as_app/css/multiline_cell.css",
            )
        }
        js = ("as_app/js/parts_table.js",)

    def get_form(self, request, obj=None, **kwargs):
        """장비별로 선택지를 제한하고 단가가 없는 업체에는 안내문을 표시한다."""
        kwargs["form"] = RepairTicketForm
        form = super().get_form(request, obj, **kwargs)
        if obj and obj.tool_id:
            parts = available_parts(obj).order_by("part_type", "name")
            field = form.base_fields["selected_parts"]
            field.queryset = parts
            if not obj.company or not obj.company.price_group:
                warning = format_html(
                    "⚠️ <strong>[{}]</strong>에 단가 그룹이 설정되어 있지 않습니다.<br>"
                    '{} 기록을 저장할 수 없으므로, <a href="{}" style="color:#b91c1c; text-decoration:underline;">'
                    "[업체관리]</a>에서 단가 그룹을 먼저 지정해주세요.",
                    obj.company.name if obj.company else "업체",
                    self.record_name,
                    reverse("admin:master_data_company_change", args=[obj.company_id])
                    if obj.company
                    else "#",
                )
                field.widget = PartsTableWidget(disabled_message=warning)
            else:
                display = widget_parts(obj, parts)
                if request.method == "POST":
                    for key, info in display.items():
                        info["quantity"] = request.POST.get(f"part_qty_{key}", info["quantity"])
                field.widget = PartsTableWidget(parts_data=display)
        if "repair_content" in form.base_fields:
            form.base_fields["repair_content"].widget = forms.TextInput(
                attrs={"placeholder": "추가 메모가 있으면 입력하세요 (선택사항)", "style": "width:100%"}
            )
        return form

    def get_queryset(self, request):
        """현재 화면에서 처리 가능한 상태의 장비와 기존 부품을 조회한다."""
        return (
            super()
            .get_queryset(request)
            .filter(status__in=self.editable_statuses)
            .select_related("company", "company__price_group", "tool", "tool__brand")
            .prefetch_related("used_parts")
        )

    def has_add_permission(self, request):
        """신규 티켓은 일괄 입고에서만 생성한다."""
        return False

    def has_delete_permission(self, request, obj=None):
        """부품 편집 중 원본 티켓 삭제를 금지한다."""
        return False

    def save_related(self, request, form, formsets, change):
        """선택한 부품을 반영하고 단가 누락으로 반영하지 못한 항목을 알린다."""
        super().save_related(request, form, formsets, change)
        missing = save_repair_cost(form.instance, form.cleaned_data.get("selected_parts"), form.quantities)
        if missing:
            company = form.instance.company
            group = company.price_group.name if company and company.price_group else "미지정"
            names = ", ".join(p.name for p in missing)
            messages.error(
                request,
                f"⚠️ 다음 부품의 [{group}] 단가가 설정되지 않았습니다: {names}. "
                "부품 관리에서 해당 단가 그룹의 가격을 먼저 입력해주세요.",
            )

    def render_change_form(self, request, context, add=False, change=False, form_url="", obj=None):
        """세트와 단가를 전달하고 중복 저장을 유도하는 보조 버튼을 숨긴다."""
        context.update(
            preset_context(obj), show_save_and_add_another=False, show_save_and_continue=False
        )
        return super().render_change_form(request, context, add, change, form_url, obj)

    def change_view(self, request, object_id, form_url="", extra_context=None):
        """편집 화면에서 별도 이력 버튼을 숨긴다."""
        context = {**(extra_context or {}), "show_history": False}
        return super().change_view(request, object_id, form_url, context)

    def response_change(self, request, obj):
        """저장 결과를 알리고 작업을 시작한 프록시 모델의 목록으로 돌아간다."""
        messages.success(request, f"{self.saved_label} ({obj})")
        return HttpResponseRedirect(reverse(f"admin:as_app_{self.opts.model_name}_changelist"))


class RepairTicketAdmin(RepairEditor):
    """대시보드와 예전 주소로 들어오는 수리 기록 등록 화면을 제공한다."""

    custom_title = "수리 기록 등록"
    list_display = [*RepairEditor.columns, "display_repair_button"]
    fieldsets = (
        RepairEditor.inbound_group,
        (
            "수리 부품 선택",
            {
                "fields": RepairEditor.parts_fields,
                "description": "해당 장비에 적용 가능한 부품/공임이 표시됩니다. 저장하면 AS 비용이 계산됩니다. 수리완료 처리는 상태 등록에서 진행하세요.",
            },
        ),
    )

    @admin.display(description="수리 기록")
    def display_repair_button(self, obj):
        """기존 수리 등록 주소를 연결한다."""
        return ticket_button(obj, "admin:as_app_repairticket_change", "🔧 수리 기록 등록")

    def has_module_permission(self, request):
        """현재 메뉴에는 견적등록만 표시한다."""
        return False


class HoldTicketAdmin(RepairEditor):
    """이전 보류 등록 경로를 유지하며 저장 시 현재 상태는 그대로 둔다."""

    custom_title = "수리보류 등록"
    record_name = "수리보류"
    saved_label = "⏸️ 수리보류 등록이 완료되었습니다."
    list_display = [*RepairEditor.columns, "display_hold_button"]
    fieldsets = (
        RepairEditor.inbound_group,
        (
            "수리보류 부품/공임 선택",
            {
                "fields": RepairEditor.parts_fields,
                "description": "견적용 부품/공임을 선택하세요. 저장하면 AS 비용이 계산됩니다. 보류 처리는 상태 등록에서 진행하세요.",
            },
        ),
    )

    @admin.display(description="수리보류")
    def display_hold_button(self, obj):
        """기존 수리보류 등록 주소를 연결한다."""
        return ticket_button(
            obj, "admin:as_app_holdticket_change", "⏸️ 수리보류 등록", color="#9333ea", hover="#7e22ce"
        )

    def has_module_permission(self, request):
        """현재 메뉴에는 상태 등록만 표시한다."""
        return False


class EstimateRegistrationAdmin(RepairEditor):
    """견적등록은 입고·수리의뢰 외에 보류 상태도 허용한다."""

    custom_title = "견적등록"
    record_name = "견적"
    saved_label = "견적 정보가 저장되었습니다."
    editable_statuses = (*RepairEditor.editable_statuses, ASTicket.Status.HOLD)
    list_display = [*RepairEditor.columns, "display_estimate_button"]
    change_form_template = "admin/as_app/estimateregistration/change_form.html"
    fieldsets = (
        (
            "상태 변경",
            {
                "fields": ("status",),
                "description": "⚠️ 상태를 변경하려면 아래 드롭다운에서 선택 후 저장하세요. 출고/수리의뢰는 이곳에서 변경할 수 없으며, 반드시 '상태 등록' 메뉴를 이용하세요.",
            },
        ),
        RepairEditor.inbound_group,
        (
            "견적/수리 부품 선택",
            {
                "fields": RepairEditor.parts_fields,
                "description": "해당 장비에 적용 가능한 부품/공임이 표시됩니다. 저장하면 AS 비용이 계산됩니다. 입고·수리의뢰 상태를 변경하지 않고 저장하면 견적완료로 바뀝니다.",
            },
        ),
    )

    @admin.display(description="견적 등록")
    def display_estimate_button(self, obj):
        """견적등록 양식에 연결한다."""
        return ticket_button(obj, "admin:as_app_estimateregistration_change", "📋 견적 등록")

    def get_form(self, request, obj=None, **kwargs):
        """출고와 외주 의뢰에 필요한 부가 입력을 우회하지 못하도록 상태 선택을 제한한다."""
        form = super().get_form(request, obj, **kwargs)
        if "status" in form.base_fields:
            allowed = {
                ASTicket.Status.INBOUND,
                ASTicket.Status.ESTIMATE_DONE,
                ASTicket.Status.REPAIRED,
                ASTicket.Status.HOLD,
                ASTicket.Status.DISPOSED,
            }
            form.base_fields["status"].choices = [
                (value, label) for value, label in ASTicket.Status.choices if value in allowed
            ]
        return form

    def save_model(self, request, obj, form, change):
        """별도 상태 선택 없이 입고·의뢰 건의 견적을 저장할 때만 견적완료로 전환한다."""
        if "status" not in form.changed_data and obj.status in (
            ASTicket.Status.INBOUND,
            ASTicket.Status.OUTSOURCED,
        ):
            obj.status = ASTicket.Status.ESTIMATE_DONE
            messages.success(request, "✅ 견적이 등록되어 '견적완료' 상태로 자동 전환되었습니다.")
        super().save_model(request, obj, form, change)
