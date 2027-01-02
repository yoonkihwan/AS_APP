"""납품 단가의 적용일 조회와 신규 등록·변경·중지 기록을 담당한다."""

from datetime import date

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef, QuerySet, Subquery

from master_data.models import Company

from .catalog_models import Item, Price, Supplier
from .source_models import CustomerItem, SupplierItem


def unpriced_items(*, sales: bool) -> QuerySet:
    """해당 거래 방향의 단가 이력이 없는 조합만 등록 후보로 둔다. 중지·예약 건은 기존 이력을 사용한다."""
    party = "customer_id" if sales else "supplier_id"
    model = CustomerItem if sales else SupplierItem
    history = Price.objects.filter(item_id=OuterRef("item_id"), **{party: OuterRef(party)})
    return model.objects.filter(~Exists(history))


def latest_prices(on: date | None, *, sales: bool, per_date: bool = False) -> QuerySet[Price]:
    """업체와 품목별로 기준일 또는 각 예약일에 유효한 마지막 이력을 찾는다."""
    field = "customer_id" if sales else "supplier_id"
    rows = Price.objects.filter(**{f"{field}__isnull": False})
    if on is not None:
        rows = rows.filter(effective_on__lte=on)
    # 중지 상태를 먼저 거르면 이전 단가가 잘못 부활하므로 최신 행을 뽑은 뒤에 검사한다.
    same = {"item_id": OuterRef("item_id"), field: OuterRef(field)}
    # 사용 중지 전에 입력한 미래 예약은 취소되며 중지 후 새로 입력한 단가는 유지한다.
    cancelled = Price.objects.filter(
        **same, is_active=False, pk__gt=OuterRef("pk"), effective_on__lte=OuterRef("effective_on"),
    )
    latest = rows.filter(**same).exclude(Exists(cancelled))
    if per_date:
        latest = latest.filter(effective_on=OuterRef("effective_on"))
    latest = latest.order_by("-effective_on", "-pk").values("pk")[:1]
    return rows.filter(pk=Subquery(latest))


def active_prices(
    on: date, *, customer: Company | int | None = None, supplier: Supplier | int | None = None,
) -> QuerySet[Price]:
    """해당 업체의 유효 단가를 반환한다. 업체 생략 시 전체 매입처를 비교한다."""
    if customer is not None and supplier is not None:
        raise ValueError("매출처와 매입처 중 한 곳만 선택하세요.")
    rows = latest_prices(on, sales=customer is not None).filter(is_active=True).select_related("item")
    if customer is not None:
        return rows.filter(customer=customer)
    if supplier is not None:
        return rows.filter(supplier=supplier)
    return rows


def owner_filter(owner: Company | Supplier) -> dict:
    """매출처와 매입처의 기본키가 같더라도 조회나 저장 방향을 혼동하지 않게 한다."""
    return {"customer": owner} if isinstance(owner, Company) else {"supplier": owner}


@transaction.atomic
def add_prices(
    owner: Company | Supplier, entries: dict[int, tuple[int, str]], on: date, user, reason: str,
) -> None:
    """신규 품목만 한 번에 추가한다. 다른 작업자가 먼저 저장했다면 전부 재확인한다."""
    # 빈 이력에는 잠글 행이 없으므로 일괄 등록과 수정 모두 거래처를 먼저 잠근다.
    type(owner).objects.select_for_update().get(pk=owner.pk)
    party = owner_filter(owner)
    if not entries or Item.objects.filter(pk__in=entries).count() != len(entries):
        raise ValidationError("등록할 품목을 다시 선택하세요.")
    if Price.objects.filter(**party, item_id__in=entries).exists():
        raise ValidationError("이미 등록한 품목이 있습니다. 목록의 단가 변경을 이용하세요.")
    Price.objects.bulk_create([
        Price(
            **party, item_id=item_id, amount=amount, supplier_code=code, effective_on=on,
            reason=reason or "최초 등록", created_by=user,
        )
        for item_id, (amount, code) in entries.items()
    ])


@transaction.atomic
def revise_price(
    owner: Company | Supplier, item: Item, user, *, version: int, effective_on: date, reason: str,
    amount: int | None = None, supplier_code: str = "", original_amount: int | None = None,
) -> None:
    """기존 단가를 덮어쓰지 않고 변경이나 사용 중지 이력을 남긴다."""
    type(owner).objects.select_for_update().get(pk=owner.pk)
    rows = Price.objects.filter(**owner_filter(owner), item=item)
    if rows.order_by("-pk").values_list("pk", flat=True).first() != version:
        raise ValidationError("다른 작업에서 단가를 변경했습니다. 화면을 새로 열고 확인하세요.")
    stop = amount is None
    if stop:
        current = active_prices(effective_on, **owner_filter(owner)).filter(item=item).first()
        if not current:
            raise ValidationError("선택한 날짜에 사용 중인 단가가 없습니다.")
        amount, supplier_code = current.amount, current.supplier_code
        original_amount = current.original_amount
    rows.create(
        **owner_filter(owner), item=item, amount=amount, supplier_code=supplier_code,
        original_amount=original_amount if isinstance(owner, Company) else None,
        effective_on=effective_on, is_active=not stop, created_by=user, reason=reason,
    )
