"""AS 대시보드의 수리 진행 상황, 매출과 바로가기 목록을 구성한다."""

from datetime import date, timedelta

from django.db.models import Count, Q, Sum
from django.urls import reverse
from django.utils import timezone

from .models import ASTicket


# 이 순서는 대시보드의 카드 순서이며 장기 미처리 집계에도 동일한 상태를 적용한다.
OPEN_STATUSES = (
    (ASTicket.Status.INBOUND, "수리 대기", "현재 수리 대기 중", "pending_actions", "#f59e0b"),
    (ASTicket.Status.ESTIMATE_DONE, "견적완료", "고객 결정 대기 중", "receipt_long", "#22c55e"),
    (ASTicket.Status.OUTSOURCED, "수리의뢰 중", "현재 외주 의뢰 중인 건수", "send", "#eab308"),
    (ASTicket.Status.HOLD, "수리보류", "비용 등의 이유로 보류 중", "pause_circle", "#f97316"),
    (ASTicket.Status.REPAIRED, "수리 완료 (미출고)", "출고 대기 중인 건수", "check_circle", "#10b981"),
)


def _status_cards(cutoff: date, overdue: Q) -> list[dict]:
    """대기 상태별 건수와 30일 이상 미처리 건수를 같은 시점에 집계한다."""
    counts = ASTicket.objects.aggregate(
        overdue=Count("pk", filter=overdue),
        **{status: Count("pk", filter=Q(status=status)) for status, *_ in OPEN_STATUSES},
    )
    history_url = reverse("admin:as_app_ashistory_changelist")
    cards = [{
        "title": "장기 미처리 대기",
        "metric": counts["overdue"],
        "footer": "30일 이상 방치된 건수",
        "icon": "warning",
        "color": "#ef4444",
        "link": f"{history_url}?inbound_date__lte={cutoff.isoformat()}",
    }]
    for status, title, footer, icon, color in OPEN_STATUSES:
        cards.append({
            "title": title, "metric": counts[status], "footer": footer, "icon": icon, "color": color,
            "link": f"{history_url}?status__exact={status}",
        })
    return cards


def _revenue(today: date) -> list[dict]:
    """수리 완료 후 출고한 건만 집계하며 한 주가 월말이나 연말에 걸쳐도 전부 포함한다."""
    monday = today - timedelta(days=today.weekday())
    amounts = ASTicket.objects.filter(status=ASTicket.Status.SHIPPED, is_free=False).aggregate(
        week=Sum("repair_cost", filter=Q(outbound_date__range=(monday, monday + timedelta(days=6)))),
        month=Sum("repair_cost", filter=Q(outbound_date__year=today.year, outbound_date__month=today.month)),
        year=Sum("repair_cost", filter=Q(outbound_date__year=today.year)),
    )
    return [
        {"title": title, "amount": f"{amounts[key] or 0:,}", "icon": icon, "color": color}
        for key, title, icon, color in [
            ("week", "이번 주 수리매출", "date_range", "#3b82f6"),
            ("month", "이번 달 수리매출", "calendar_month", "#8b5cf6"),
            ("year", "이번 년도 수리매출", "event_note", "#6366f1"),
        ]
    ]


def dashboard_callback(request, context):
    """상태와 매출 카드 및 거래처·브랜드를 함께 조회하는 세 목록을 전달한다."""
    today = timezone.localdate()
    cutoff = today - timedelta(days=30)
    overdue = Q(inbound_date__lte=cutoff, status__in=[status for status, *_ in OPEN_STATUSES])
    tickets = ASTicket.objects.select_related("company", "tool__brand")
    waiting = tickets.order_by("inbound_date", "created_at")
    context.update({
        "kpi": _status_cards(cutoff, overdue),
        "revenue_data": _revenue(today),
        "long_pending_tickets_list": waiting.filter(overdue)[:5],
        "pending_tickets": waiting.filter(status=ASTicket.Status.INBOUND)[:5],
        "recent_shipped": tickets.filter(status=ASTicket.Status.SHIPPED).order_by("-outbound_date", "-updated_at")[:5],
    })
    return context
