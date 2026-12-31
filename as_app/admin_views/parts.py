"""수리부품과 수리세트 목록에서 단가와 적용 장비를 관리한다."""

from django import forms
from django.contrib import admin
from django.db.models import Prefetch
from django.http import JsonResponse
from django.urls import path
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe

from as_project.admin_mixins import CustomTitleMixin, NoRelatedButtonsMixin
from master_data.admin_base import TabAdmin

from ..forms import PartForm
from ..models import CompanyCategory, PartPrice, Tool


class ApplicableToolsMixin:
    """부품과 수리세트에서 공용·장비별 적용 범위를 같은 방식으로 표시한다."""

    @admin.display(description="적용 장비")
    def display_tools(self, obj):
        """적용 장비가 많으면 첫 장비를 보여주고 나머지를 접어 둔다."""
        tools = list(obj.tools.all())
        if not tools:
            return "공용 (전체 적용)"
        if len(tools) == 1:
            return format_html('<span style="color:#4b5563;">{}</span>', str(tools[0]))
        return format_html(
            '<details style="cursor: pointer;">'
            '<summary style="color: #6366f1; outline: none;"><strong>{}</strong> 외 {}건 '
            '<span style="font-size: 0.75rem;">▼</span></summary>'
            '<div style="margin-top: 6px; padding: 8px 10px; background-color: #f3f4f6; '
            'border-radius: 6px; font-size: 0.8rem; color: #4b5563; line-height: 1.4;">{}</div></details>',
            str(tools[0]),
            len(tools) - 1,
            ", ".join(map(str, tools)),
        )


class PartAdmin(ApplicableToolsMixin, CustomTitleMixin, NoRelatedButtonsMixin, TabAdmin):
    """부품별 단가 그룹과 적용 장비를 관리한다."""

    active_tab = "part"
    form = PartForm
    custom_title = "수리부품 관리"
    list_display = ["brand", "part_type", "name", "code", "formatted_price", "remarks", "display_tools"]
    list_filter = ["brand", "part_type", "tools__brand"]
    search_fields = ["name", "code"]
    autocomplete_fields = ["brand"]
    filter_horizontal = ["tools"]
    list_per_page = 20
    ordering = ["brand__name", "name"]
    change_list_template = "admin/as_app/part/change_list.html"

    class Media:
        """현재 화면에 필요한 스타일과 스크립트를 연결한다."""

        css = {"all": ("as_app/css/part_admin.css",)}

    def get_form(self, request, obj=None, **kwargs):
        """현재 존재하는 단가 그룹마다 독립된 입력란을 만든다."""
        form_attrs = {}
        categories = CompanyCategory.objects.all().order_by("name")
        for cat in categories:
            field_name = f"price_group_{cat.id}"
            form_attrs[field_name] = forms.IntegerField(
                label=f"{cat.name} 단가", min_value=0, max_value=2_147_483_647,
                required=False,
                widget=forms.NumberInput(attrs={"placeholder": f"{cat.name} 단가 입력"}),
            )

        kwargs["form"] = type("DynamicPartForm", (self.form,), form_attrs)
        return super().get_form(request, obj, **kwargs)

    fieldsets = (
        (
            "수리부품 기본 정보",
            {
                "fields": (
                    "brand",
                    "part_type",
                    "name",
                    "code",
                    "remarks",
                ),
            },
        ),
        (
            "적용 장비",
            {
                "fields": ("tools",),
                "description": "이 부품이 사용되는 장비를 선택하세요. 공용 부품은 여러 장비를 선택할 수 있습니다.",
            },
        ),
    )

    def get_fieldsets(self, request, obj=None):
        """모든 그룹의 단가 입력란을 비고 앞에 배치하고 클래스의 기본 설정은 그대로 둔다."""
        title, options = self.fieldsets[0]
        fields = options["fields"]
        prices = [
            f"price_group_{pk}"
            for pk in CompanyCategory.objects.order_by("name").values_list("pk", flat=True)
        ]
        updated = (*fields[:-1], *prices, fields[-1])
        return ((title, {**options, "fields": updated}), *self.fieldsets[1:])

    def save_related(self, request, form, formsets, change):
        """단가가 0원이면 저장하고, 입력을 비웠을 때에만 해당 단가를 지운다."""
        super().save_related(request, form, formsets, change)
        if isinstance(form, PartForm):
            for cat in form.categories:
                field_name = f"price_group_{cat.id}"
                price_val = form.cleaned_data.get(field_name)
                if price_val is not None:
                    PartPrice.objects.update_or_create(
                        part=form.instance, category=cat, defaults={"price": price_val}
                    )
                else:
                    PartPrice.objects.filter(part=form.instance, category=cat).delete()

    def get_queryset(self, request):
        """부품 관리 목록에서 등록 단가와 그 단가를 사용하는 그룹을 한 번에 조회한다."""
        prices = PartPrice.objects.select_related("category").order_by("category__name")
        return super().get_queryset(request).select_related("brand").prefetch_related(
            "tools__brand", Prefetch("group_prices", queryset=prices)
        )

    @admin.display(description="단가")
    def formatted_price(self, obj):
        """그룹이 한 곳뿐이어도 실제 등록 단가를 표시하고 미등록 상태를 0원과 구별한다."""
        group_prices = list(obj.group_prices.all())
        if not group_prices:
            return "단가 미설정"
        if len(group_prices) == 1:
            row = group_prices[0]
            return f"{row.category.name} · {row.price:,}원"
        low = min(row.price for row in group_prices)
        high = max(row.price for row in group_prices)
        default_price_str = f"{low:,}원" if low == high else f"{low:,}~{high:,}원"

        prices = format_html_join(
            mark_safe("<br>"),
            "<b>{}</b>: {}원",
            ((row.category.name, f"{row.price:,}") for row in group_prices),
        )
        return format_html(
            '<details style="cursor: pointer;">'
            '<summary style="color: #6366f1; outline: none; font-weight: bold;">'
            '{} <span style="font-weight: normal; color: #6b7280; font-size: 0.8rem;">'
            '(단가 {}개)</span> <span style="font-size: 0.75rem;">▼</span></summary>'
            '<div style="margin-top: 6px; padding: 8px 10px; background-color: #f3f4f6; '
            'border-radius: 6px; font-size: 0.8rem; color: #4b5563; line-height: 1.5;">{}</div></details>',
            default_price_str,
            len(group_prices),
            prices,
        )


class RepairPresetAdmin(ApplicableToolsMixin, CustomTitleMixin, NoRelatedButtonsMixin, TabAdmin):
    """수리 세트 관리 - 자주 사용하는 부품 조합을 프리셋으로 관리"""

    active_tab = "preset"
    custom_title = "수리세트 관리"

    list_display = ["brand", "name", "display_parts", "display_total_price", "display_tools"]
    list_filter = ["brand"]
    search_fields = ["name"]
    autocomplete_fields = ["brand"]
    filter_horizontal = ["parts", "tools"]
    list_per_page = 20
    ordering = ["brand__name", "name"]
    change_list_template = "admin/as_app/repairpreset/change_list.html"

    class Media:
        """현재 화면에 필요한 스타일과 스크립트를 연결한다."""

        js = ("as_app/js/preset_brand_cascade.js",)

    fieldsets = (
        (
            "세트 기본 정보",
            {
                "fields": (
                    "brand",
                    "name",
                ),
            },
        ),
        (
            "포함 부품/공임",
            {
                "fields": ("parts",),
                "description": "이 세트에 포함할 부품과 공임을 선택하세요.",
            },
        ),
        (
            "적용 장비",
            {
                "fields": ("tools",),
                "description": "이 세트가 표시될 장비를 선택하세요. 비워두면 모든 장비에 표시됩니다.",
            },
        ),
    )

    @admin.display(description="포함 부품")
    def display_parts(self, obj):
        """포함 부품 중 앞의 네 항목을 요약한다."""
        parts = obj.parts.all()
        if parts:
            return ", ".join(p.name for p in parts[:4])
        return "-"

    @admin.display(description="합계 금액")
    def display_total_price(self, obj):
        """세트의 기본 단가 합계를 표시한다."""
        return f"{obj.total_price:,}원"

    def get_urls(self):
        """브랜드별 장비(Tool) 목록 API 엔드포인트 추가"""
        custom_urls = [
            path(
                "api/tools-for-brand/<int:brand_id>/",
                self.admin_site.admin_view(self.api_tools_for_brand),
                name="api_tools_for_brand",
            ),
        ]
        return custom_urls + super().get_urls()

    def api_tools_for_brand(self, request, brand_id):
        """특정 브랜드에 속한 장비 목록을 JSON으로 반환"""
        tools = Tool.objects.filter(brand_id=brand_id).values("id", "model_name")
        return JsonResponse({"tools": list(tools)})

    def has_module_permission(self, request):
        """사이드바에 표시하지 않음 (PartAdmin에서 통합 관리)"""
        return False
