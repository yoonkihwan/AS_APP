"""월마감 인쇄본과 엑셀에서 공용으로 쓰는 고객사 전달 항목과 집계 기준이다."""

from calendar import monthrange
from datetime import date
from typing import NamedTuple

from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

from .completed import CompletedRow, amounts

KINDS = {"delivery": "납품", "as": "AS"}
HEADERS = ("완료일", "구분", "문서번호", "납품 품목 · 수량 / AS 내역", "담당자 / 부서",
           "공급가액", "부가세", "합계금액", "세금계산서")
NOTICE = "검토용   |   예시상사   ·   실제 거래에 사용할 수 없습니다."


class Summary(NamedTuple):
    """금액은 건수에 관계없이 모두 원 단위다."""

    label: str
    count: int
    supply: int
    vat: int
    total: int


def summaries(rows: list[CompletedRow]) -> list[Summary]:
    """분할 납품과 AS의 부가세를 재계산하지 않고 각 완료 건의 확정 금액을 합한다."""
    groups = {kind: [] for kind in KINDS}
    for row in rows:
        groups[row.kind].append(row)
    result = [Summary(KINDS[kind], **amounts(items)) for kind, items in groups.items()]
    result.append(Summary("월 합계", **amounts(rows)))
    return result


def buyer_line(value: str) -> str:
    """거래처명에 붙여넣은 개행은 한 칸으로 바꿔 표지 높이를 일정하게 유지한다."""
    return " ".join(clean(value).split())


def period(month: date) -> str:
    """완료일 기준 대상 월의 첫날과 마지막 날을 표시한다."""
    last = monthrange(month.year, month.month)[1]
    return f"{month:%Y.%m}.01 ~ {month:%Y.%m}.{last}"


def invoice_label(row: CompletedRow) -> str:
    """기존 AS의 날짜 없는 확인 기록은 유지하며 출고일을 발행일로 추정하지 않는다."""
    if row.invoiced:
        return f"발행 확인\n{row.invoice_day:%Y.%m.%d}" if row.invoice_day else "발행 확인"
    return "미확인" if row.total else "금액 없음"


def clean(value: str) -> str:
    """인쇄할 수 없는 제어 문자를 제거하고 셀 내부의 줄바꿈을 통일한다."""
    text = ILLEGAL_CHARACTERS_RE.sub("", value or "").replace("\ufffe", "").replace("\uffff", "")
    return text.replace("\r\n", "\n").replace("\r", "\n")
