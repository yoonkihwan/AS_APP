"""대조가 끝난 근거 행을 검토본의 독립된 SQLite DB에 한 번만 등록한다."""

from collections import Counter
from datetime import date

from django.conf import settings
from django.db import connection, transaction
from django.db.models import Q

from delivery.models import CustomerItem, Item, Price, Supplier, SupplierItem
from master_data.models import Company, OutsourceCompany

from .catalog_selection import prepare


def _reason(row: dict) -> str:
    """거래처명이나 원본 경로를 메모로 복사하지 않고 문서 종류와 날짜·행의 근거를 남긴다."""
    name = {"statement": "거래명세서", "quote": "견적서 최종단가", "order": "매입 발주서"}[row["kind"]]
    location = row["source"] + (f" · {row['row']}행" if "row" in row and row["source"].startswith("X") else "")
    return f"과거 자료 · {name} · {row['date']} · {location}"


@transaction.atomic
def apply_history(rows: list[dict], user, today: date) -> Counter:
    """운영 DB, 권한 없는 계정, 기존 업체나 코드와 충돌하는 자료에는 쓰지 않는다."""
    if not getattr(settings, "DELIVERY_REVIEW", False) or connection.vendor != "sqlite":
        raise ValueError("독립된 검토용 SQLite만 사용할 수 있습니다.")
    if not (user.is_active and user.is_staff and user.has_perm("delivery.use_delivery")):
        raise ValueError("납품 검토 권한이 필요합니다.")
    products, profiles, decisions = prepare(rows, today)
    firms = {party for sales, party, item in decisions if not sales}
    numbers = {fields[0] for fields in profiles.values()}
    if (Company.objects.filter(Q(name__in=profiles) | Q(business_number__in=numbers)).exists()
            or OutsourceCompany.objects.filter(name__in=firms).exists()
            or Item.objects.filter(code__startswith="REF-").exists()):
        raise ValueError("기존 업체·품목 또는 이전 등록분과 겹칩니다. 덮어쓰지 않습니다.")
    if len(numbers) != len(profiles):
        raise ValueError("같은 사업자등록번호의 상호를 먼저 확인하세요.")
    customers, suppliers, items = {}, {}, {}
    for party, (number, owner, address) in sorted(profiles.items()):
        customers[party] = Company.objects.create(
            name=party, estimate_company_name=party, business_number=number, representative=owner, address=address,
        )
    for party in sorted(firms):
        suppliers[party] = Supplier.objects.create(company=OutsourceCompany.objects.create(name=party), order_name=party)
    # 고객 또는 공급처가 검증된 품목만 등록한다. REF 코드는 고객 문서에 인쇄하지 않는다.
    keys = sorted({key for _, _, key in decisions})
    for i, identity in enumerate(keys, 1):
        row = products[identity]
        items[identity] = Item(code=f"REF-{i:05d}", name=row["name"], spec=row["spec"], unit=row["unit"])
    Item.objects.bulk_create(items.values())
    counts = Counter(items=len(items), customers=len(customers), suppliers=len(suppliers))
    sales_links, buy_links, prices = [], [], []
    for (sales, party, identity), decision in decisions.items():
        item = items[identity]
        observed = decision.observed_on
        if sales:
            owner = {"customer": customers[party]}
            sales_links.append(CustomerItem(**owner, item=item, observed_on=observed))
        else:
            owner = {"supplier": suppliers[party]}
            buy_links.append(SupplierItem(**owner, item=item, observed_on=observed))
        row = decision.row
        if row is None:
            counts["sales_pending" if sales else "purchase_pending"] += 1
            counts["conflicts"] += int(decision.conflict)
            continue
        prices.append(Price(
            **owner, item=item, amount=row["amount"], original_amount=decision.original,
            supplier_code="" if sales else row["code"], effective_on=date.fromisoformat(row["date"]),
            reason=_reason(row), created_by=user,
        ))
        counts[row["kind"]] += 1
    CustomerItem.objects.bulk_create(sales_links)
    SupplierItem.objects.bulk_create(buy_links)
    Price.objects.bulk_create(prices)
    return counts
