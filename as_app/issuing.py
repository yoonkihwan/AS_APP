"""AS 발행 데이터와 장비별 청구액을 검증하고 문서 원본을 이력에 보관한다."""

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .admin_views.pricing import estimate_price, repair_amounts
from .admin_views.protection import adjustment_error, lock_tickets
from .models import ASDocument, ASTicket
from .utils.pdf_statement import repair_statement_pdf

Status = ASTicket.Status
ESTIMATE_STATES = (Status.REPAIRED, Status.SHIPPED, Status.SHIPPED_UNREPAIRED, Status.HOLD, Status.ESTIMATE_DONE)


def _group(ids: list[int]) -> list[ASTicket]:
    """다른 업체나 삭제된 티켓, 중복 선택이 섞여 있으면 일부만 발행하지 않는다."""
    if not ids or len(ids) != len(set(ids)) or len(lock_tickets(ids)) != len(ids):
        raise ValidationError("출력할 장비를 다시 선택하세요.")
    rows = list(
        ASTicket.objects.filter(pk__in=ids).select_related("tool", "company")
        .prefetch_related("ticket_used_parts").order_by("pk")
    )
    if len({row.company_id for row in rows}) != 1:
        raise ValidationError("같은 매출처의 장비만 선택하세요.")
    return rows


def _text(value, required=False) -> str:
    """인쇄할 품명과 비고에서 제어문자와 비정상 입력을 거른다."""
    if not isinstance(value, str):
        raise ValidationError("문자 항목을 확인하세요.")
    return forms.CharField(max_length=200, required=required, strip=True).clean(value)


def _estimate(row: dict, ticket: ASTicket) -> dict:
    """미리보기의 품목별 원 단위 금액을 서버에서 다시 계산한다."""
    if ticket.status not in ESTIMATE_STATES:
        raise ValidationError("장비 상태가 변경되었습니다.")
    parts = row.get("parts")
    if not isinstance(parts, list) or not parts or not all(isinstance(part, dict) for part in parts):
        raise ValidationError("부품 또는 공임을 한 줄 이상 입력하세요.")
    items = []
    money = forms.IntegerField(min_value=0, max_value=2_147_483_647)
    for part in parts:
        quantity = forms.IntegerField(min_value=1, max_value=99999).clean(part.get("quantity"))
        price = money.clean(part.get("unit_price"))
        items.append({
            "name": _text(part.get("name"), True), "code": _text(part.get("code", "")),
            "quantity": quantity, "unit_price": price, "amount": quantity * price,
            "remark": _text(part.get("remark", "")),
        })
    total = sum(p["amount"] for p in items)
    net = money.clean(row.get("nego_price"))
    if total != money.clean(row.get("total_price")):
        raise ValidationError("부품·공임의 단가와 수량을 다시 확인하세요.")
    if ticket.is_free and net:
        raise ValidationError("무상 수리 장비의 최종네고가는 0원입니다.")
    if getattr(settings, "DELIVERY_REVIEW", False):
        # 검토본에서 견적서의 숫자는 수리기록과 항상 일치해야 한다. 위·변조한 요청도 거절한다.
        expected = [(part.quantity, part.applied_price) for part in ticket.ticket_used_parts.all()]
        if ticket.is_free and not expected:
            expected.append((1, 0))
        if ([(item["quantity"], item["unit_price"]) for item in items] != expected
                or net != (0 if ticket.is_free else estimate_price(total))
                or (ticket.status != Status.SHIPPED_UNREPAIRED and net != repair_amounts(ticket)[0])):
            raise ValidationError("수량 또는 금액이 등록된 수리 기록과 다릅니다. AS 이력에서 확인하세요.")
    return {
        "ticket_id": ticket.pk, "company_name": _text(row.get("company_name"), True),
        "model_name": _text(row.get("model_name"), True), "serial_number": _text(row.get("serial_number", "")),
        "parts": items, "total_price": total, "nego_price": net, "is_free": ticket.is_free,
    }


def _existing(ids: list[int], kind: str, snapshot: list[dict]) -> ASDocument | None:
    """같은 문서를 반복 요청하면 원본을 반환하고 다른 구성의 중복 발행은 거절한다."""
    documents = ASDocument.objects.filter(tickets__in=ids, kind=kind, voided_at=None).distinct()
    doc = documents.first()
    if doc and doc.snapshot != snapshot:
        raise ValidationError("이미 발행한 문서가 있습니다. 발행 이력에서 재출력하거나 취소 후 다시 발행하세요.")
    return doc


@transaction.atomic
def issue_estimate(rows: list[dict], user) -> ASDocument:
    """인쇄용 변경은 발행본에만 저장한다. PDF가 만들어져야 견적 발행 상태를 바꾼다."""
    from .utils.pdf_export import generate_custom_pdf_estimate

    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValidationError("견적서 입력을 확인하세요.")
    ids = [forms.IntegerField(min_value=1, max_value=2**63 - 1).clean(row.get("ticket_id")) for row in rows]
    tickets = _group(ids)
    payload = dict(zip(ids, rows))
    snapshot = [_estimate(payload[ticket.pk], ticket) for ticket in tickets]
    if len({row["company_name"] for row in snapshot}) != 1:
        raise ValidationError("출력할 매출처명을 한 가지로 입력하세요.")
    previous = _existing(ids, ASDocument.Kind.ESTIMATE, snapshot)
    if previous:
        return previous
    error = adjustment_error(ids, statement=False)
    if error:
        raise ValidationError(error)
    doc = ASDocument.objects.create(
        company_name=snapshot[0]["company_name"], kind=ASDocument.Kind.ESTIMATE,
        supply=sum(row["nego_price"] for row in snapshot), vat=sum(row["nego_price"] // 10 for row in snapshot),
        snapshot=snapshot, created_by=user, pdf=b"",
    )
    doc.pdf = generate_custom_pdf_estimate([{**r, "number": doc.number} for r in snapshot]).getvalue()
    doc.save(update_fields=["pdf"])
    doc.tickets.add(*tickets)
    ASTicket.objects.filter(pk__in=ids).update(estimate_status=True)
    return doc


@transaction.atomic
def issue_statement(ids: list[int], user) -> ASDocument:
    """같은 매출처의 수리 출고 완료분만 모아 장비별 금액을 명세서로 확정한다."""
    tickets = _group(ids)
    company = tickets[0].company
    snapshot = []
    for ticket in tickets:
        if (ticket.status != Status.SHIPPED or not ticket.outbound_date
                or not ticket.inbound_date <= ticket.outbound_date <= timezone.localdate()):
            raise ValidationError("출고일이 유효한 수리 출고 완료 장비만 선택하세요.")
        supply, vat, total = repair_amounts(ticket)
        snapshot.append({
            "ticket_id": ticket.pk, "company_name": company.estimate_company_name or company.name,
            "model_name": ticket.tool.model_name, "serial_number": ticket.serial_number,
            "date": ticket.outbound_date.isoformat(), "manager": ticket.manager,
            "supply": supply, "vat": vat, "total": total, "is_free": ticket.is_free,
        })
    previous = _existing(ids, ASDocument.Kind.STATEMENT, snapshot)
    if previous:
        return previous
    doc = ASDocument.objects.create(
        company_name=snapshot[0]["company_name"], kind=ASDocument.Kind.STATEMENT,
        supply=sum(row["supply"] for row in snapshot), vat=sum(row["vat"] for row in snapshot),
        snapshot=snapshot, created_by=user, pdf=b"",
    )
    doc.pdf = repair_statement_pdf(doc, company)
    doc.save(update_fields=["pdf"])
    doc.tickets.add(*tickets)
    return doc


@transaction.atomic
def void_document(document: ASDocument, reason: str, user) -> None:
    """정정 시 발행본과 취소 근거를 유지하고 계산서에 이미 연결된 건은 보호한다."""
    reason = _text(reason, True)
    ids = lock_tickets(document.tickets.values("pk"))
    document = ASDocument.objects.select_for_update().get(pk=document.pk)
    if document.voided_at:
        raise ValidationError("이미 취소한 문서입니다.")
    if adjustment_error(ids, statement=False) or ASTicket.objects.filter(pk__in=ids, tax_invoice=True).exists():
        raise ValidationError("세금계산서 확인 내역이 있습니다. 문서 취소 전에 정산 내역을 확인하세요.")
    document.voided_at = timezone.now()
    document.voided_by = user
    document.reason = reason
    document.save(update_fields=["voided_at", "voided_by", "reason"])
    if document.kind == ASDocument.Kind.ESTIMATE:
        ASTicket.objects.filter(pk__in=ids).update(estimate_status=False)
