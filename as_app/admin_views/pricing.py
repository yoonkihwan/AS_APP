"""AS 수리 및 견적에 적용할 거래처 단가, 사용 부품 및 비용 계산을 관리한다."""

from collections.abc import Iterable

from django.db.models import Q, QuerySet

from ..models import ASTicket, Part, PartPrice, RepairPreset


def estimate_price(total: int) -> int:
    """기존 견적서와 동일하게 합계에서 10%를 할인하고 원 미만을 버린다."""
    return total * 9 // 10


def repair_amounts(ticket: ASTicket) -> tuple[int, int, int]:
    """출고 명세와 월마감에 같은 공급가액·세액·합계를 사용한다."""
    if ticket.status == ASTicket.Status.SHIPPED_UNREPAIRED or ticket.is_free:
        return 0, 0, 0
    # 기존 합계는 공급가액 + (공급가액 // 10)이므로 역산 시 올림으로 복원한다.
    total = ticket.repair_cost
    supply = (total * 10 + 10) // 11
    return supply, total - supply, total


def _snapshots(ticket: ASTicket) -> dict:
    """마스터 단가 변경이나 단가 삭제로 기존 견적의 수량·단가가 바뀌지 않게 한다."""
    return {row.part_id: row for row in ticket.ticket_used_parts.all()}


def _price_map(ticket: ASTicket, part_ids: Iterable[int]) -> dict[int, int]:
    """다른 업체의 단가로 대체하지 않고 현재 단가 그룹의 값만 가져온다."""
    if not ticket.company.price_group_id:
        return {}
    return dict(
        PartPrice.objects.filter(
            category_id=ticket.company.price_group_id, part_id__in=part_ids
        ).values_list("part_id", "price")
    )


def available_parts(ticket: ASTicket) -> QuerySet[Part]:
    """장비가 지정된 부품과 적용 장비를 따로 지정하지 않은 공용 부품을 합친다."""
    return Part.objects.filter(
        Q(tools=ticket.tool_id) | Q(tools__isnull=True) | Q(tickets=ticket)
    ).distinct()


def widget_parts(ticket: ASTicket, parts: QuerySet[Part]) -> dict[int, dict]:
    """선택 위젯에서 단가 미지정과 0원을 구별할 수 있도록 가격을 전달한다."""
    prices = _price_map(ticket, [part.pk for part in parts])
    snapshots = _snapshots(ticket)
    return {
        part.pk: {
            "name": part.name,
            "code": part.code,
            "price": snapshots[part.pk].applied_price if part.pk in snapshots else prices.get(part.pk),
            "quantity": snapshots[part.pk].quantity if part.pk in snapshots else 1,
            "part_type": part.part_type,
        }
        for part in parts
    }


def preset_context(ticket: ASTicket | None) -> dict[str, list]:
    """부품 및 세트에 포함된 공임의 매출처별 단가를 한 번에 조회한다."""
    if not ticket or not ticket.tool_id:
        return {"repair_presets": [], "parts_meta": []}
    parts = list(available_parts(ticket))
    presets = (
        RepairPreset.objects.filter(Q(tools=ticket.tool_id) | Q(tools__isnull=True))
        .distinct()
        .prefetch_related("parts")
    )
    # 세트에는 해당 장비의 개별 선택 목록에 없는 부품도 들어 있을 수 있다.
    part_ids = {part.pk for part in parts}
    part_ids.update(part.pk for preset in presets for part in preset.parts.all())
    prices = _price_map(ticket, part_ids)
    prices.update({key: row.applied_price for key, row in _snapshots(ticket).items()})
    data = []
    for preset in presets:
        items = preset.parts.all()
        data.append(
            {
                "id": preset.pk,
                "name": preset.name,
                "part_ids": [p.pk for p in items if p.part_type == "part"],
                "labor_ids": [p.pk for p in items if p.part_type == "labor"],
                "total_price": sum(prices.get(p.pk, 0) for p in items),
            }
        )
    return {
        "repair_presets": data,
        "parts_meta": [
            {"id": part.pk, "part_type": part.part_type, "price": prices.get(part.pk)} for part in parts
        ],
    }


def update_cost(ticket: ASTicket) -> None:
    """저장된 품목·수량에 10% 할인과 부가세를 순서대로 적용한다."""
    # 이력 화면에서 인라인 편집 전 미리 불러온 목록을 사용하지 않는다.
    total = sum(price * qty for price, qty in ticket.ticket_used_parts.values_list("applied_price", "quantity"))
    supply = 0 if ticket.is_free else estimate_price(total)
    cost = supply + supply // 10
    if ticket.repair_cost != cost:
        ticket.repair_cost = cost
        ticket.save(update_fields=["repair_cost"])


def save_repair_cost(ticket: ASTicket, selected: Iterable[Part] | None,
                     quantities: dict[int, int] | None = None) -> list[Part]:
    """선택 유지분은 수량만, 새로 고른 부품은 등록 단가와 수량을 함께 기록한다."""
    missing = []
    if selected is not None:
        selected = {part.pk: part for part in selected}
        prices = _price_map(ticket, selected)
        current = _snapshots(ticket)
        missing = [p for pk, p in selected.items() if pk not in prices and pk not in current]
        ticket.ticket_used_parts.exclude(part_id__in=selected).delete()
        for pk, part in selected.items():
            row = current.get(pk)
            qty = (quantities or {}).get(pk, row.quantity if row else 1)
            if row:
                if row.quantity != qty:
                    row.quantity = qty
                    row.save(update_fields=["quantity"])
            elif pk in prices:
                ticket.ticket_used_parts.create(part=part, applied_price=prices[pk], quantity=qty)
    update_cost(ticket)
    return missing
