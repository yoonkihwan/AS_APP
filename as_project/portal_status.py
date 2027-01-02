"""포털에 표시할 미처리 업무를 담당자의 조회 권한과 각 원장 기준으로 집계한다."""

from dataclasses import dataclass
from datetime import date

from django.urls import reverse

from as_app.models import ASTicket
from delivery.completed import completed_rows
from delivery.issue_lists import issued_statements
from delivery.order_issues import order_stage_counts
from tool_inventory.models import TodoItem


@dataclass(frozen=True)
class WorkItem:
    """숫자와 함께 집계 단위, 동일한 필터를 적용한 화면 주소를 제공한다."""

    key: str
    label: str
    detail: str
    count: int
    url: str


def _delivery_status(today: date) -> list[WorkItem]:
    """발주와 납품은 기간 제한 없이 집계하고 계산서 확인은 이번 달 마감 내역만 조회한다."""
    orders = order_stage_counts()
    pending = issued_statements("waiting").count()
    # 청구 대상은 무상·발행 완료·정정 필요 건을 제외하는 완료 대장의 규칙을 그대로 쓴다.
    month = today.replace(day=1)
    unconfirmed = sum(row.billable for row in completed_rows(start=month, end=today))
    return [
        WorkItem("waiting", "입고 대기", "발송한 발주서", orders.get("waiting", 0),
                 reverse("delivery:order_issues", query={"state": "waiting"})),
        WorkItem("partial", "부분 입고", "잔량이 있는 발주서", orders.get("partial", 0),
                 reverse("delivery:order_issues", query={"state": "partial"})),
        WorkItem("statement", "납품 대기", "거래명세서 발행분", pending,
                 reverse("delivery:statement_issues", query={"state": "waiting"})),
        WorkItem("tax", "세금계산서 미확인", f"{month.month}월 납품·AS 완료분", unconfirmed,
                 reverse("delivery:closing", query={"month": month.isoformat()[:7], "tax": "no"})),
    ]


def portal_status(user, today: date) -> list[WorkItem]:
    """직원에게만 건수를 보여주며 납품 권한이 없으면 매입·마감 데이터는 조회하지 않는다."""
    if not (user.is_authenticated and user.is_active and user.is_staff):
        return []
    inbound = ASTicket.Status.INBOUND
    items = [
        WorkItem("todo", "재고 할 일", "미완료 항목", TodoItem.objects.filter(is_done=False).count(),
                 reverse("tool_admin:index", fragment="todo-panel")),
        WorkItem("repair", "AS 수리 대기", "입고 상태 장비", ASTicket.objects.filter(status=inbound).count(),
                 reverse("admin:as_app_ashistory_changelist", query={"mf_status": inbound})),
    ]
    if user.has_perm("delivery.use_delivery"):
        items.extend(_delivery_status(today))
    return items
