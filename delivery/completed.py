"""실제 납품일과 AS 출고일로 한 번만 집계하는 완료 대장. 월마감 출력도 같은 행을 읽는다."""

from dataclasses import dataclass, replace
from datetime import date

from django.core.signing import Signer
from django.db.models import Exists, OuterRef, Prefetch, QuerySet
from django.utils import timezone

from as_app.admin_views.pricing import repair_amounts
from as_app.models import ASTicket, TicketUsedPart

from .models import InvoiceEntry, Statement, StatementLine


@dataclass(frozen=True)
class CompletedRow:
    """납품 한 회차 또는 출고 장비 한 대의 고객 전달용 정보와 확인 상태다."""

    kind: str
    pk: int
    customer_id: int
    customer_name: str
    business_number: str
    day: date
    number: str
    description: str
    manager: str
    supply: int
    vat: int
    invoiced: bool
    invoice_day: date | None
    batch_id: int | None
    version: int
    quote_id: int | None = None
    warning: str = ""

    @property
    def total(self) -> int:
        """부가세를 다시 계산하지 않고 해당 원문서의 결제액을 합친다."""
        return self.supply + self.vat

    @property
    def billable(self) -> bool:
        """이전 발행분, 무상 및 금액 확인 필요 건은 선택할 수 없다."""
        return not self.invoiced and self.total > 0 and not self.warning

    @property
    def token(self) -> str:
        """동일한 수량이라도 발행 취소나 업체·금액 변경 뒤에는 새로 확인하도록 한다."""
        signature = Signer(salt="delivery.invoice").signature(repr(self))
        return f"{self.kind}:{self.pk}:{signature}"


def _billing(source, legacy: bool, day=None) -> dict:
    """기존 확인을 존중한다. AS 체크만 남은 과거 건에 날짜를 추측해 넣지 않는다."""
    entries = source.billing_entries.all()
    entry = next((e for e in entries if e.active), None)
    return {
        "invoiced": bool(entry or legacy),
        "invoice_day": entry.batch.issued_on if entry else day,
        "batch_id": entry.batch_id if entry else None,
        "version": max((e.pk for e in entries), default=0),
    }


def _confirmed(source, current: CompletedRow) -> CompletedRow:
    """이미 확인한 거래는 단가·품목명 변경 뒤에도 기록 당시 내역을 유지한다."""
    entry = next((e for e in source.billing_entries.all() if e.active), None)
    if not entry:
        return current
    warning = current.warning
    if (entry.batch.customer_id != current.customer_id
            or entry.batch.business_number.replace("-", "").strip() != current.business_number.replace("-", "").strip()):
        warning = "사업자번호 변경 확인"
    elif (entry.day, entry.supply, entry.vat) != (current.day, current.supply, current.vat):
        warning = "발행 후 원거래 변동 확인"
    return replace(current, description=entry.description, supply=entry.supply, vat=entry.vat,
                   manager=entry.manager, warning=warning)


def _customer(company) -> dict:
    """업체를 표시명으로 합치지 않고 공용 업체 키를 사용한다."""
    return {
        "customer_id": company.pk, "customer_name": company.estimate_company_name or company.name,
        "business_number": company.business_number,
    }


def _changed_number(original: str, current: str) -> bool:
    """견적에 번호가 있을 때만 하이픈과 앞뒤 공백을 제외해 사업자번호를 대조한다."""
    return bool(original) and original.replace("-", "").strip() != current.replace("-", "").strip()


def _delivery(row: Statement) -> CompletedRow:
    """매입처나 내부 메모를 제외하고 명세서에 실제 적힌 품목과 수량을 싣는다."""
    quote = row.quote
    items = []
    for line in row.lines.all():
        item = line.quote_line
        spec = f" ({item.spec})" if item.spec else ""
        items.append(f"{item.name}{spec} {line.quantity:,} {item.unit}")
    customer = _customer(quote.customer)
    changed = _changed_number(quote.business_number, customer["business_number"])
    return CompletedRow(
        "delivery", row.pk, day=row.delivered_on, number=row.number, description=" · ".join(items),
        manager=row.department or quote.department, supply=row.subtotal, vat=row.tax, quote_id=quote.pk,
        warning="사업자번호 변경 확인" if changed else "",
        **customer, **_billing(row, bool(quote.tax_on), quote.tax_on),
    )


def _repair(row: ASTicket) -> CompletedRow:
    """수리대상과 교체 부품을 적고 비고·증상·가격 그룹 같은 내부 정보는 제외한다."""
    supply, vat, _ = repair_amounts(row)
    unrepaired = row.status == ASTicket.Status.SHIPPED_UNREPAIRED
    label = "미수리 반출" if unrepaired else ("무상 수리" if row.is_free else "수리")
    details = [f"{row.tool.model_name} (S/N {row.serial_number}) {label}"]
    if not unrepaired:
        details.extend(f"{r.part.name} × {r.quantity}" for r in row.ticket_used_parts.all())
    return CompletedRow(
        "as", row.pk, day=row.outbound_date, number=f"AS-{row.pk:05d}", description=" · ".join(details),
        manager=row.manager, supply=supply, vat=vat, **_customer(row.company), **_billing(row, row.tax_invoice),
        warning="미수리 비용 확인" if unrepaired and row.repair_cost else "",
    )


def _sources(start: date | None, end: date | None) -> tuple[QuerySet[Statement], QuerySet[ASTicket]]:
    """현황판과 완료 대장 모두 원거래의 실제 완료일로 기간을 제한한다."""
    today = timezone.localdate()
    end = min(end or today, today)
    deliveries = Statement.objects.filter(
        cancelled_at=None, quote__cancelled_at=None, quote__is_draft=False, delivered_on__lte=end,
    )
    repairs = ASTicket.objects.filter(
        status__in=[ASTicket.Status.SHIPPED, ASTicket.Status.SHIPPED_UNREPAIRED], outbound_date__lte=end,
    )
    if start:
        deliveries = deliveries.filter(delivered_on__gte=start)
        repairs = repairs.filter(outbound_date__gte=start)
    return deliveries, repairs


def billable_count(*, start: date, end: date) -> int:
    """현황판은 월마감 문구·품목·정정 이력을 만들지 않고 확인 가능한 유상 건수만 센다."""
    deliveries, repairs = _sources(start, end)
    active = InvoiceEntry.objects.filter(active=True)
    # 명세서 수량과 단가는 음수가 될 수 없어 둘 다 양수인 행이 있으면 유상이다.
    paid = StatementLine.objects.filter(statement_id=OuterRef("pk"), quantity__gt=0, quote_line__price__gt=0)
    pending = deliveries.filter(
        Exists(paid), ~Exists(active.filter(statement_id=OuterRef("pk"))), quote__tax_on=None,
    ).values_list("quote__business_number", "quote__customer__business_number")
    # Python의 공백 제거 규칙으로 대장과 동일하게 번호가 바뀐 거래를 제외한다.
    sales = sum(not _changed_number(old, new) for old, new in pending.iterator())
    # 무상과 미수리 출고는 수리비가 남아 있어도 확인할 수 없다.
    return sales + repairs.filter(
        ~Exists(active.filter(ticket_id=OuterRef("pk"))), status=ASTicket.Status.SHIPPED,
        is_free=False, repair_cost__gt=0, tax_invoice=False,
    ).count()


def completed_rows(*, start: date | None = None, end: date | None = None, customer_id: int | None = None,
                   statement_ids=None, ticket_ids=None) -> list[CompletedRow]:
    """진행 중, 취소, 미래일과 완료일 누락을 제외한다. 빈 선택은 전체 조회로 확대하지 않는다."""
    deliveries, repairs = _sources(start, end)
    invoices = Prefetch("billing_entries", queryset=InvoiceEntry.objects.select_related("batch"))
    deliveries = deliveries.select_related("quote__customer").prefetch_related(
        invoices, Prefetch("lines", queryset=StatementLine.objects.select_related("quote_line").order_by("pk")),
    )
    repairs = repairs.select_related("company", "tool").prefetch_related(
        invoices, Prefetch("ticket_used_parts", queryset=TicketUsedPart.objects.select_related("part").order_by("pk")),
    )
    if customer_id is not None:
        deliveries = deliveries.filter(quote__customer_id=customer_id)
        repairs = repairs.filter(company_id=customer_id)
    if statement_ids is not None:
        deliveries = deliveries.filter(pk__in=statement_ids)
    if ticket_ids is not None:
        repairs = repairs.filter(pk__in=ticket_ids)
    rows = [_confirmed(s, _delivery(s)) for s in deliveries] + [_confirmed(t, _repair(t)) for t in repairs]
    return sorted(rows, key=lambda row: (row.day, row.customer_name, row.kind, row.pk))


def amounts(rows) -> dict:
    """화면과 이력에서 동일한 건별 공급가액, 세액, 부가세 포함 총액을 사용한다."""
    rows = list(rows)
    supply = sum(r.supply for r in rows)
    vat = sum(r.vat for r in rows)
    return {"count": len(rows), "supply": supply, "vat": vat, "total": supply + vat}
