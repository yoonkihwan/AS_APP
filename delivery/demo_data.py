"""전용 로컬 검토 DB에서만 사용할 가상 거래를 최초 실행 때 준비한다."""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from master_data.models import Company, OutsourceCompany

from .models import Item, OrderLine, Price, PurchaseOrder, Quote, QuoteLine, Receipt, Supplier


@transaction.atomic
def seed_examples(user):
    """저장 전 견적, 주문 확정, 부분 입고의 세 지점에서 검토를 시작할 수 있게 한다."""
    today = timezone.localdate()
    start = today - timedelta(days=60)
    customer = Company.objects.create(
        name="고객사 A", estimate_company_name="고객사 A 주식회사", representative="가상대표 A",
        address="가상시 테스트로 10", business_number="000-00-00000",
    )
    second = Company.objects.create(
        name="고객사 D", estimate_company_name="고객사 D 주식회사", representative="가상대표 D",
        address="가상시 테스트로 20", business_number="000-00-00001",
    )
    items = []
    for code, name, spec, price in [("F-10", "필터", "10 µm 표준형", 18000),
                                    ("N-20", "노즐", "Ø 2.0 mm", 30000), ("S-12", "소켓", "12 mm", 24000)]:
        item = Item.objects.create(code=code, name=name, spec=spec)
        items.append(item)
        Price.objects.create(customer=customer, item=item, amount=price, effective_on=start, created_by=user)
    Price.objects.create(customer=second, item=items[0], amount=19000, effective_on=start, created_by=user)
    Item.objects.create(code="AD-30", name="어댑터", spec="3/8 인치")
    vendors = []
    for key in ["B", "C"]:
        vendors.append(Supplier.objects.create(
            company=OutsourceCompany.objects.create(name=f"공급사 {key}"),
            contact=f"담당자 {key}", email=f"order-{key.lower()}@example.com", terms="별도 협의", show_price=key == "C",
        ))
    rates = [(0, 0, "BF-010", 12000), (0, 1, "BN-020", 21000), (1, 0, "CF-10", 12500)]
    for vendor, item, code, amount in rates:
        Price.objects.create(supplier=vendors[vendor], item=items[item], supplier_code=code,
                             amount=amount, effective_on=start, created_by=user)
    for stage, label in enumerate(["작성 중", "주문 확정", "부분 입고"]):
        quoted = today - timedelta(days=stage + 1)
        quote = Quote.objects.create(
            customer=customer, customer_name=customer.estimate_company_name, business_number=customer.business_number,
            representative=customer.representative, address=customer.address, department="생산기술팀",
            title=f"필터 및 노즐 납품 검토 · {label}", created_by=user, due_on=today + timedelta(days=1),
            quoted_on=quoted, is_draft=stage == 0, issued_on=quoted if stage else None,
            sent_on=quoted if stage else None, confirmed_on=quoted if stage else None,
        )
        lines = []
        for index, (amount, qty) in enumerate([(18000, 10), (30000, 2)]):
            item = items[index]
            lines.append(QuoteLine.objects.create(
                quote=quote, item=item, name=item.name, code=item.code, unit=item.unit,
                spec=item.spec, price=amount, quantity=qty, on_hand=6 if stage == 2 and index == 0 else 0,
            ))
    # 마지막 예시만 발주 두 건과 부분 입고를 갖는다. 실물 툴 데이터는 만들지 않는다.
    for index, vendor in enumerate(vendors):
        order = PurchaseOrder.objects.create(
            quote=quote, supplier=vendor, supplier_name=vendor.company.name, contact=vendor.contact,
            email=vendor.email, terms=vendor.terms, show_price=vendor.show_price, place="본사 자재실",
            created_by=user, ordered_on=today - timedelta(days=2), sent_on=today - timedelta(days=2),
            expected_on=today - timedelta(days=1),
        )
        for supplier, item, code, amount in rates:
            if supplier == index:
                line = OrderLine.objects.create(order=order, quote_line=lines[item], supplier_code=code,
                                                quantity=2, price=amount)
                Receipt.objects.create(line=line, quantity=1 if index else 2, received_on=today - timedelta(days=1),
                                       next_on=today if index else None, location="본사 자재실", created_by=user)
