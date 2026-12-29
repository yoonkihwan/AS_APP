"""체크한 입출고 이력과 재고 내역을 기존 엑셀 양식으로 내보낸다."""

from collections.abc import Iterable
from io import BytesIO
from urllib.parse import quote

from django.db.models import QuerySet
from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font

from .data import filename_stem, history_title, selected_items, stock_lines


def _workbook(
    title: str, name: str, headings: list[str], widths: list[int], rows: Iterable
) -> HttpResponse:
    """머리글과 열 너비를 적용하고 한글 파일명을 유지해 통합 문서를 반환한다."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = title
    sheet.append(headings)
    for cell, width in zip(sheet[1], widths, strict=True):
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center")
        sheet.column_dimensions[cell.column_letter].width = width
    for row in rows:
        sheet.append(row)
    buffer = BytesIO()
    workbook.save(buffer)
    filename = f"{name}_{timezone.now():%Y%m%d_%H%M}.xlsx"
    response = HttpResponse(
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(filename)}"
    return response


def stock_excel(queryset: QuerySet) -> HttpResponse:
    """선택 품목의 보유 수량과 시리얼을 PDF와 같은 기준으로 출력한다."""
    return _workbook(
        "재고현황", "선택_재고내역", ["브랜드", "모델명", "수량", "재고 내역(시리얼)"],
        [15, 30, 10, 50], stock_lines(queryset),
    )


def history_excel(queryset: QuerySet) -> HttpResponse:
    """입고 재고에는 공급사와 입고일, 출고 장비에는 매출처와 출고일을 표시한다."""
    items = selected_items(queryset)
    title = history_title(items, "입출고이력내역")
    rows = []
    for item in items:
        released = item.status == "출고"
        day = item.release_date if released else item.date
        company = item.release_company if released else item.supplier
        rows.append((
            item.tool.brand.name, item.tool.model_name, item.serial or "S/N 없음",
            item.get_status_display(), str(day) if day else "-", company.name if company else "-",
        ))
    return _workbook(
        "입출고이력", filename_stem(title),
        ["브랜드", "모델명", "시리얼번호", "상태", "처리일자", "거래처"],
        [15, 25, 25, 10, 15, 20], rows,
    )
