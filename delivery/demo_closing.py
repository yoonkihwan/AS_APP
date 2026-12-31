"""검토 전용 DB에만 같은 매출처의 납품과 AS가 함께 있는 사례를 준비한다."""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from as_app.models import ASTicket, Part, PartPrice, TicketUsedPart
from master_data.models import Brand, Company, CompanyCategory, Tool

from .models import Item, Price, Quote, QuoteLine, Statement, StatementLine
from .revision_archive import archive_document


@transaction.atomic
def seed_closing_examples(user) -> None:
    """기존 거래는 그대로 두고 전용 업체, 유상·무상 출고와 아직 출고하지 않은 장비를 추가한다."""
    if Company.objects.filter(name="예시정밀").exists():
        return
    today = timezone.localdate()
    earlier = today - timedelta(days=2)
    group = CompanyCategory.objects.create(name="검토용 수리단가")
    customer = Company.objects.create(
        name="예시정밀", estimate_company_name="예시정밀 주식회사", business_number="000-00-00003",
        representative="예시대표", address="가상시 테스트로 30", price_group=group,
    )
    q = Quote.objects.create(
        customer=customer, customer_name=customer.estimate_company_name, business_number=customer.business_number,
        representative=customer.representative, address=customer.address, department="구매팀",
        title="월마감 검토 · 보유분 납품", created_by=user, due_on=today, quoted_on=earlier,
        issued_on=earlier, sent_on=earlier, confirmed_on=earlier,
    )
    sheet = Statement.objects.create(quote=q, created_by=user, department=q.department, issued_on=today,
                                      sent_on=today, delivered_on=today)
    for code, qty, price in [("F-10", 2, 18000), ("N-20", 1, 30000)]:
        item = Item.objects.get(code=code)
        Price.objects.create(customer=customer, item=item, amount=price, effective_on=earlier, created_by=user)
        row = QuoteLine.objects.create(
            quote=q, item=item, name=item.name, code=item.code, unit=item.unit, spec=item.spec, price=price,
            quantity=qty, on_hand=qty,
        )
        StatementLine.objects.create(statement=sheet, quote_line=row, quantity=qty)
    archive_document(q)
    archive_document(sheet)

    brand = Brand.objects.create(name="검토용 공구")
    tool = Tool.objects.create(brand=brand, model_name="토크 렌치 TW-10")
    parts = []
    for name, code, kind, price in [
        ("실링 교체", "SE-01", "part", 10000), ("정밀 점검 공임", "LB-01", "labor", 30000),
    ]:
        part = Part.objects.create(brand=brand, name=name, code=code, part_type=kind)
        part.tools.add(tool)
        PartPrice.objects.create(part=part, category=group, price=price)
        parts.append((part, price))
    for serial, complete, free in [("DEMO-101", True, False), ("DEMO-102", True, True), ("DEMO-103", False, False)]:
        ticket = ASTicket.objects.create(
            company=customer, inbound_date=earlier, manager="보전팀", tool=tool, serial_number=serial,
            status=ASTicket.Status.SHIPPED if complete else ASTicket.Status.INBOUND,
            outbound_date=today if complete else None, repair_cost=49500 if complete and not free else 0,
            is_free=free, symptom="정밀 점검 요청",
        )
        if complete:
            for part, price in parts:
                TicketUsedPart.objects.create(ticket=ticket, part=part, applied_price=price,
                                              quantity=2 if part.part_type == "part" else 1)
