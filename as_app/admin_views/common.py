"""AS 목록의 상태, 업체, 비용, 수리 내역과 작업 버튼을 표시한다."""

from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html, format_html_join
from unfold.decorators import display

from ..models import ASTicket, Brand, Company, Part


def ticket_filters(*, outbound=True, invoice=False) -> list[dict]:
    """화면별 입·출고 기간과 계산서 필터를 독립된 목록으로 반환한다."""
    fields = [
        {"key": "status", "label": "상태", "type": "choices", "field": "status"},
        {
            "key": "company",
            "label": "매출처",
            "type": "fk",
            "field": "company",
            "model": Company,
            "searchable": True,
        },
        {"key": "brand", "label": "브랜드", "type": "fk", "field": "tool__brand", "model": Brand},
        {"key": "inbound_date", "label": "입고일", "type": "date_range"},
    ]
    if outbound:
        fields.append({"key": "outbound_date", "label": "출고일", "type": "date_range"})
    if invoice:
        fields.append(
            {"key": "tax_invoice", "label": "세금계산서", "type": "boolean", "field": "tax_invoice"}
        )
    return fields


def ticket_button(ticket: ASTicket, route: str, label: str, *, color="#6366f1", hover="#4f46e5") -> str:
    """각 관리자 화면에 등록된 개별 티켓 처리 주소로 이동하는 버튼을 만든다."""
    return format_html(
        '<a href="{}" style="display:inline-flex; align-items:center; gap:6px; '
        "padding:6px 14px; border-radius:6px; font-size:0.8rem; "
        "font-weight:600; text-decoration:none; background:{}; color:#fff; "
        'transition:all .15s ease;" '
        """onmouseover="this.style.background='{}'" onmouseout="this.style.background='{}'">{}</a>""",
        reverse(route, args=[ticket.pk]),
        color,
        hover,
        color,
        label,
    )


def _part_label(part: Part) -> str:
    """공임과 부품을 구분하고 코드가 있는 경우 품명 뒤에 붙인다."""
    code = f" ({part.code})" if part.code else ""
    label = "공임" if part.part_type == "labor" else "부품"
    return f"[{label}] {part.name}{code}"


def repair_summary(ticket: ASTicket, *, compact=False, remarks="") -> str:
    """공임 우선, 단가 내림차순으로 정렬해 상태 목록은 짧게, 그 외에는 펼침형으로 표시한다."""
    rows = sorted(
        ticket.ticket_used_parts.all(),
        key=lambda row: (row.part.part_type != "labor", -row.applied_price),
    )
    if not rows:
        return remarks or "-"
    first = rows[0]
    label = _part_label(first.part)
    if first.quantity > 1:
        label += f" × {first.quantity}"
    if compact:
        if len(rows) == 1:
            return format_html("<span>{}</span>", label)
        return format_html("<span><strong>{}</strong> 외 {}건</span>", label, len(rows) - 1)
    if len(rows) == 1:
        summary = format_html(
            '<span title="{}">{}</span>', f"{label} ({first.applied_price * first.quantity:,}원)", label
        )
        return format_html("<div>{}{}</div>", summary, remarks) if remarks else summary

    # 부품명·코드는 직원이 직접 입력하므로 HTML 구조와 분리해서 이스케이프한다.
    details = format_html_join(
        "",
        '<div style="padding:2px 0;">{} <span style="opacity:0.7;">({}원)</span></div>',
        ((f"{_part_label(row.part)} × {row.quantity}", f"{row.applied_price * row.quantity:,}") for row in rows),
    )
    return format_html(
        '<details style="cursor:pointer;">'
        '<summary style="color:#6366f1; outline:none;">'
        '<strong>{}</strong> 외 {}건 <span style="font-size:0.75rem;">▼</span></summary>'
        '<div style="margin-top:4px; padding:6px 8px; '
        "background-color:rgba(99,102,241,0.06); border-radius:6px; "
        'font-size:0.82rem; line-height:1.5;">{}</div></details>{}',
        label,
        len(rows) - 1,
        details,
        remarks,
    )


def cost_documents(ticket: ASTicket, *, include_tax: bool) -> str:
    """견적서 목록과 통합 이력에 필요한 문서별 처리 표시를 수리 비용 아래에 붙인다."""
    documents = [("견적", ticket.estimate_status)]
    if include_tax:
        documents.append(("세금", ticket.tax_invoice))
    labels = format_html_join(
        "",
        '<span class="doc-label {}">{} {}</span>',
        (
            ("doc-yes" if issued else "doc-no", name, "✓" if issued else "✗")
            for name, issued in documents
        ),
    )
    amount = "무상" if ticket.is_free else f"{ticket.repair_cost or 0:,}원"
    if ticket.status == ASTicket.Status.SHIPPED_UNREPAIRED:
        amount = "미수리 · 청구 0원"
    return format_html(
        '<div class="cell-wrap"><span class="cell-main">{}</span><span class="cell-sub">{}</span></div>',
        amount,
        labels,
    )


class StatusBadgeMixin:
    """표준 상태 코드를 CSS 배지에 연결한다."""

    @display(description="상태")
    def display_status(self, obj):
        """티켓의 상태값과 한글 표시명을 함께 출력한다."""
        return format_html(
            '<span class="status-badge" data-status="{}">{}</span>',
            obj.status,
            obj.get_status_display(),
        )


class CompositeDisplayMixin:
    """AS 목록에서 공용으로 쓰는 두 줄 표시와 수리 내역을 제공한다."""

    @admin.display(description="매출처 · 담당자")
    def display_company_info(self, obj):
        """업체명 아래에 담당자가 있는 경우에만 보조 행을 추가한다."""
        company_name = obj.company.name if obj.company_id else "-"
        if obj.manager:
            return format_html(
                '<div class="cell-wrap"><span class="cell-main">{}</span>'
                '<span class="cell-sub">{}</span></div>',
                company_name,
                obj.manager,
            )
        return format_html('<span class="cell-main">{}</span>', company_name)

    @admin.display(description="장비 · S/N")
    def display_tool_info(self, obj):
        """모델과 시리얼 번호를 한 칸에 표시한다."""
        return format_html(
            '<div class="cell-wrap"><span class="cell-main">{}</span>'
            '<span class="cell-sub">S/N: {}</span></div>',
            str(obj.tool) if obj.tool_id else "-",
            obj.serial_number or "-",
        )

    @admin.display(description="입고일 / 출고일")
    def display_dates(self, obj):
        """날짜가 없는 쪽은 대시로 표시한다."""
        return format_html(
            '<div class="cell-wrap"><span class="cell-main">{}</span>'
            '<span class="cell-sub">{}</span></div>',
            obj.inbound_date.strftime("%Y-%m-%d") if obj.inbound_date else "-",
            obj.outbound_date.strftime("%Y-%m-%d") if obj.outbound_date else "-",
        )

    @admin.display(description="수리 내역")
    def display_repair_summary(self, obj):
        """출고와 견적 발행 목록에서 사용 부품과 공임을 펼쳐 본다."""
        return repair_summary(obj)

    @admin.display(description="수리 비용")
    def formatted_repair_cost(self, obj):
        """저장된 AS 비용을 천 단위로 구분해 표시한다."""
        return f"{obj.repair_cost or 0:,}원"
