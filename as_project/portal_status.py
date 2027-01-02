"""포털에 표시할 미처리 업무를 담당자의 조회 권한과 각 원장 기준으로 집계한다."""

from dataclasses import dataclass
from datetime import date, timedelta

from django.db.models import Count, F, Value
from django.urls import reverse

from as_app.models import ASTicket
from delivery.completed import completed_rows
from delivery.issue_lists import issued_statements
from delivery.order_issues import order_stage_counts
from tool_inventory.models import Inventory, TodoItem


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


def _movements(source: str, start: date, today: date) -> tuple:
    """입고일과 출고일을 따로 집계해 이미 출고된 장비의 입고도 포함한다."""
    if source == "tool":
        # 현행 전체 재고만 조회한다. 출고를 취소한 장비는 출고 수량에 포함하지 않는다.
        records = Inventory.objects.all()
        inbound = (records, "date", "supplier")
        outbound = (records.filter(status="출고"), "release_date", "release_company")
    else:
        records = ASTicket.objects.all()
        shipped = (ASTicket.Status.SHIPPED, ASTicket.Status.SHIPPED_UNREPAIRED)
        inbound = (records, "inbound_date", "company")
        outbound = (records.filter(status__in=shipped), "outbound_date", "company")

    def grouped(series: tuple, direction: str, *, detail: bool):
        """같은 날의 두 종류를 구분하고 동명 업체와 같은 모델명의 다른 장비를 분리한다."""
        entries, field, party = series
        keys = {"day": F(field), "flow": Value(direction)}
        if detail:
            keys.update(model=F("tool__model_name"), partner=F(f"{party}__name"),
                        model_key=F("tool_id"), partner_key=F(f"{party}_id"))
        rows = entries.filter(**{f"{field}__range": (start, today)}).order_by()
        return rows.values(**keys).annotate(amount=Count("pk"))

    def combined(*, detail: bool):
        """정정 또는 취소한 내역을 각 원장에서 같은 기준으로 조회한다."""
        return grouped(inbound, "in", detail=detail).union(grouped(outbound, "out", detail=detail), all=True)

    totals = list(combined(detail=False))
    recent = combined(detail=True).order_by("-day", "-flow", "model", "model_key", "partner_key")[:5]
    return totals, recent


def portal_movements(user, today: date, source: str | None = None) -> dict:
    """직원에게 최근 일주일의 추이와 같은 기간의 최신 다섯 품목을 제공한다."""
    if not (user.is_authenticated and user.is_active and user.is_staff):
        return {}
    start = today - timedelta(days=6)
    # 기본은 툴 입출고다. 그 주에 툴 내역이 비어 있을 때만 AS 내역을 먼저 표시한다.
    selected = "as" if source == "as" else "tool"
    totals, recent = _movements(selected, start, today)
    if not totals and source not in ("as", "tool"):
        repairs, rows = _movements("as", start, today)
        if repairs:
            selected, totals, recent = "as", repairs, rows
    days = {start + timedelta(days=n): {"received": 0, "released": 0} for n in range(7)}
    for row in totals:
        days[row["day"]]["received" if row["flow"] == "in" else "released"] = row["amount"]
    largest = max(max(day.values()) for day in days.values())
    step = max(1, (largest + 3) // 4)
    return {
        "source": selected, "start": start, "recent": list(recent) if totals else [],
        "days": days.items(), "scale": step * 4, "ticks": [step * n for n in range(4, -1, -1)],
        "received": sum(day["received"] for day in days.values()),
        "released": sum(day["released"] for day in days.values()),
    }
