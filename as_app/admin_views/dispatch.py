"""상태 등록과 기존 출고·수리의뢰 화면의 날짜 처리와 의뢰 내역 기록을 공유한다."""

from datetime import date

from django.contrib import admin, messages
from django.db import transaction
from django.db.models import QuerySet
from django.http import HttpRequest
from django.template.response import TemplateResponse
from django.utils import timezone

from ..models import ASTicket, OutsourceCompany
from .protection import lock_tickets

OUTSOURCE_FIELDS = ("status", "outsource_company", "outsource_date", "repair_content")


def selected_date(request: HttpRequest, field: str, *, required=False) -> date | None:
    """구 출고 목록의 직접 제출은 날짜가 필수이고 나머지는 미입력 시 오늘로 처리한다."""
    value = request.POST.get(field, "")
    if not value and not required:
        return timezone.localdate()
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        messages.error(request, "올바른 날짜 형식이 아닙니다.")
        return None


def valid_shipping_day(request: HttpRequest, queryset: QuerySet, day: date) -> bool:
    """출고는 실제 입고일과 오늘 사이에서만 가능하다."""
    if day > timezone.localdate() or queryset.filter(inbound_date__gt=day).exists():
        messages.error(request, "출고일은 선택한 장비의 입고일부터 오늘까지여야 합니다.")
        return False
    return True


def shipping_page(
    screen: admin.ModelAdmin,
    request: HttpRequest,
    queryset: QuerySet,
    *,
    title: str,
    today: date,
    action: str,
) -> TemplateResponse:
    """공용 날짜 선택 양식에서 상태 등록 목록으로 보낼 항목과 출고 동작을 지정한다."""
    pks = list(queryset.values_list("pk", flat=True))
    context = {
        **screen.admin_site.each_context(request),
        "title": title,
        "ticket_count": len(pks),
        "selected_pks": pks,
        "today": today.isoformat(),
        "opts": screen.model._meta,
        "action_name": action,
        "action_checkbox_name": admin.helpers.ACTION_CHECKBOX_NAME,
    }
    return TemplateResponse(request, "admin/as_app/outbound_date_select.html", context)


def outsource_input(request: HttpRequest) -> tuple[OutsourceCompany, date] | None:
    """한 건과 여러 건의 의뢰에 동일한 업체·날짜 검사를 적용한다."""
    company_id = request.POST.get("outsource_company")
    if not company_id:
        messages.error(request, "의뢰업체를 선택해야 합니다.")
        return None
    outsource_date = selected_date(request, "outsource_date")
    if outsource_date is None:
        return None
    try:
        company = OutsourceCompany.objects.get(pk=company_id)
    except (OutsourceCompany.DoesNotExist, ValueError):
        messages.error(request, "존재하지 않는 의뢰업체입니다.")
        return None
    return company, outsource_date


def assign_outsource(ticket: ASTicket, company: OutsourceCompany, outsource_date: date) -> None:
    """기존 작업자의 메모 뒤에 새 의뢰업체와 의뢰일을 추가한다."""
    ticket.status = ASTicket.Status.OUTSOURCED
    ticket.outsource_company = company
    ticket.outsource_date = outsource_date
    note = f"{company.name} 수리의뢰 ({outsource_date:%Y-%m-%d}~)"
    ticket.repair_content = f"{ticket.repair_content}\n{note}" if ticket.repair_content else note


@transaction.atomic
def bulk_outsource(
    screen: admin.ModelAdmin, request: HttpRequest, queryset: QuerySet
) -> TemplateResponse | None:
    """입고 상태만 선택했는지 확인하고 선택한 업체로 일괄 의뢰한다."""
    selected = lock_tickets(queryset.values("pk"))
    queryset = queryset.filter(pk__in=selected)
    if queryset.exclude(status=ASTicket.Status.INBOUND).exists():
        messages.error(
            request, "입고 상태가 아닌 항목이 포함되어 있습니다. 입고 상태인 항목만 선택해 주세요."
        )
        return None
    if request.POST.get("confirm") != "yes":
        context = {
            **screen.admin_site.each_context(request),
            "title": "수리의뢰 처리 (의뢰업체 선택)",
            "queryset": queryset,
            "companies": OutsourceCompany.objects.order_by("name"),
            "default_date": timezone.localdate().isoformat(),
            "action_checkbox_name": admin.helpers.ACTION_CHECKBOX_NAME,
        }
        return TemplateResponse(request, "admin/as_app/action_outsource.html", context)

    selection = outsource_input(request)
    if not selection:
        return None
    company, outsource_date = selection
    tickets = list(queryset)
    for ticket in tickets:
        assign_outsource(ticket, company, outsource_date)
    updated = ASTicket.objects.bulk_update(tickets, fields=OUTSOURCE_FIELDS)
    messages.success(request, f"{updated}건이 수리의뢰 처리되었습니다. (의뢰업체: {company.name})")
    return None
