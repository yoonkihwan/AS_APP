"""AS 수리 및 견적에 적용할 거래처 단가, 사용 부품 및 비용 계산을 관리한다."""

from collections.abc import Iterable

from django.db.models import Q, QuerySet

from ..models import ASTicket, Part, PartPrice, RepairPreset


def estimate_price(total: int) -> int:
    """기존 견적서와 동일하게 합계에서 10%를 할인하고 원 미만을 버린다."""
    return int(total * 0.9)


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
    return Part.objects.filter(Q(tools=ticket.tool_id) | Q(tools__isnull=True)).distinct()


def widget_parts(ticket: ASTicket, parts: QuerySet[Part]) -> dict[int, dict]:
    """선택 위젯에서 단가 미지정과 0원을 구별할 수 있도록 가격을 전달한다."""
    prices = _price_map(ticket, [part.pk for part in parts])
    return {
        part.pk: {
            "name": part.name,
            "code": part.code,
            "price": prices.get(part.pk),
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


def save_repair_cost(ticket: ASTicket, selected: Iterable[Part] | None) -> list[Part]:
    """선택이 유지된 부품의 단가를 보존하고 저장에서 빠진 미설정 부품을 반환한다."""
    missing = []
    # 입력란이 없으면 기존 연결을 보존하고, 빈 선택이면 모두 해제한다.
    if selected is not None:
        selected = set(selected)
        prices = _price_map(ticket, [p.pk for p in selected])
        current = set(ticket.used_parts.all())
        missing = [p for p in selected if p.pk not in prices]
        valid = selected - set(missing)
        # 기존 동작에 따라 선택 해제 및 단가 미설정 부품만 연결에서 제외한다.
        removed = current - valid
        if removed:
            ticket.ticket_used_parts.filter(part__in=removed).delete()
        # 새로 선택한 항목에만 현재 단가를 기록한다.
        for part in valid - current:
            ticket.ticket_used_parts.create(part=part, applied_price=prices[part.pk])

    # 할인과 부가세 각각에서 원 미만을 버리므로 한 번의 곱셈으로 합치지 않는다.
    total = sum(row.applied_price for row in ticket.ticket_used_parts.all())
    cost = int(estimate_price(total) * 1.1)
    if ticket.repair_cost != cost:
        ticket.repair_cost = cost
        ticket.save(update_fields=["repair_cost"])
    return missing
