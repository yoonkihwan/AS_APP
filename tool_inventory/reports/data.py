"""관리 목록과 인쇄 자료에 쓰는 현행 재고·입출고 집계 기준을 관리한다."""

from collections.abc import Iterator
from itertools import groupby
from typing import NamedTuple

from django.db.models import Prefetch, QuerySet

from tool_inventory.models import Inventory


class StockLine(NamedTuple):
    """품목별 표에 공통으로 표시하는 한 줄이다."""

    brand: str
    model: str
    quantity: int
    serials: str


def current_stock(tools: QuerySet) -> QuerySet:
    """현재 재고가 있는 품목과 수량 집계용 장비들을 두 번의 조회로 가져온다."""
    # 같은 재고 행에 두 조건을 함께 적용해야 구 재고와 현행 출고가 섞이지 않는다.
    stock = Inventory.objects.filter(status="재고").only("tool_id", "serial").order_by("date")
    return (
        tools.filter(inventory__status="재고", inventory__is_legacy=False)
        .distinct()
        .select_related("brand")
        .prefetch_related(Prefetch("inventory_set", queryset=stock, to_attr="stock_items"))
    )


def serial_text(items: list[Inventory], *, for_screen: bool = False) -> str:
    """시리얼은 입고 순으로 나열하고 번호 없는 실물은 개수로 표시한다."""
    serials = [item.serial for item in items if item.serial]
    parts = [", ".join(serials)] if serials else []
    missing = len(items) - len(serials)
    if missing:
        label = f"S/N 없음: {missing}개"
        parts.append(f"({label})" if for_screen else label)
    return " / ".join(parts) or "-"


def stock_lines(tools: QuerySet) -> Iterator[StockLine]:
    """전체 또는 선택한 현행 재고 품목을 브랜드·모델 순서로 출력한다."""
    for tool in tools.order_by("brand__name", "model_name"):
        items = tool.stock_items
        yield StockLine(tool.brand.name, tool.model_name, len(items), serial_text(items))


def selected_items(queryset: QuerySet) -> list[Inventory]:
    """목록 선택 범위를 유지한 채 업체와 품목을 미리 조회한다."""
    return list(
        queryset.select_related("tool__brand", "supplier", "release_company")
        .order_by("tool__brand__name", "tool__model_name", "date")
    )


def history_title(items: list[Inventory], default: str) -> str:
    """전부 출고이고 매출처가 확인될 때만 출고리스트 제목을 쓴다."""
    if all(item.status == "출고" for item in items):
        companies = {item.release_company.name for item in items if item.release_company}
        if companies:
            name = next(iter(companies)) if len(companies) == 1 else "다중업체"
            return f"({name}) 출고리스트"
    return default


def history_lines(items: list[Inventory]) -> Iterator[StockLine]:
    """선택한 이력에 한해 브랜드와 모델명이 같은 장비를 한 행으로 묶는다."""
    def tool_label(item: Inventory) -> str:
        """기존 PDF의 브랜드·품목 표시 문자열 정렬 순서를 유지한다."""
        return str(item.tool)

    for _, group in groupby(sorted(items, key=tool_label), key=tool_label):
        members = list(group)
        tool = members[0].tool
        yield StockLine(tool.brand.name, tool.model_name, len(members), serial_text(members))


def filename_stem(title: str) -> str:
    """기존 다운로드 파일명의 공백과 빈 괄호 정리 규칙을 적용한다."""
    return title.replace(" ", "_").replace("()", "")
