"""월마감 내역을 날짜·금액 열로 검색하고 인쇄할 수 있는 고객용 엑셀로 만든다."""

from datetime import date
from io import BytesIO
from unicodedata import east_asian_width

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.page import PageMargins
from openpyxl.worksheet.worksheet import Worksheet

from .closing_documents_common import (
    HEADERS, KINDS, NOTICE, buyer_line, clean, invoice_label, period, summaries,
)
from .completed import CompletedRow

_WIDTHS = (15, 8, 20, 49, 19, 17, 16, 18, 18)
_INK = "192943"
_ACCENT = "244D75"
_LIGHT = "EFF3F8"
_RULE = Border(bottom=Side(style="thin", color="C5D1DE"))


def _pieces(value: str, width: int) -> list[tuple[str, int]]:
    """한글 폭과 개행을 고려해 Excel의 행 높이 한도를 넘을 때만 이어쓰기 행을 만든다."""
    text = clean(value).expandtabs(2)
    pieces = []
    start, used, lines = 0, 0, 1
    for i, char in enumerate(text):
        step = 2 if east_asian_width(char) in "WFA" else 1
        if char == "\n" or used + step > width * 0.7:
            if lines == 15:
                pieces.append((text[start:i], lines))
                start, lines = i, 0
            lines += 1
            used = 0
        if char != "\n":
            used += step
    pieces.append((text[start:], lines))
    return pieces


def _cell(sheet: Worksheet, row: int, col: int, value, *, span=1, align="center",
          size=10, bold=False, color=_INK, bg=None, line=False, wrap=False) -> None:
    """고객이 입력한 수식과 오류 코드는 문자열로, 일반 금액과 일자는 Excel 값으로 저장한다."""
    cell = sheet.cell(row, col)
    if isinstance(value, date):
        cell.value = value
        cell.number_format = "yyyy-mm-dd"
    elif isinstance(value, int) and abs(value) < 10**15:
        cell.value = value
        cell.number_format = "#,##0"
    elif value is not None:
        # 15자리를 초과하는 금액은 끝자리가 바뀌지 않게 숫자 문자열로 보존한다.
        cell.value = clean(str(value))
        cell.data_type = "s"
    cell.font = Font(name="맑은 고딕", size=size, color=color, bold=bold)
    cell.alignment = Alignment(horizontal=align, vertical="center", wrap_text=wrap,
                               indent=int(align != "center"), shrink_to_fit=not wrap)
    if bg:
        cell.fill = PatternFill("solid", fgColor=bg)
    if line:
        cell.border = _RULE
    if span > 1:
        sheet.merge_cells(start_row=row, end_row=row, start_column=col, end_column=col + span - 1)


def _header(sheet: Worksheet, buyer: str, month: date, rows: list[CompletedRow]) -> None:
    """월 합계는 명세서와 AS 비용을 한 번씩만 합산하고 표의 필터 범위에서 분리한다."""
    for index, height in enumerate((43, 30, 23, 9, 25, 25, 25, 28, 12, 29), 1):
        sheet.row_dimensions[index].height = height
    _cell(sheet, 1, 1, "월마감 내역서", span=6, align="left", bold=True, size=21)
    _cell(sheet, 1, 7, f"{month:%Y년 %m월}", span=3, align="right", bold=True, size=16, color=_ACCENT)
    _cell(sheet, 2, 1, "수신", span=2, bold=True, bg=_LIGHT)
    _cell(sheet, 2, 3, buyer, span=4, align="left", bold=True, size=12, wrap=True)
    sheet.row_dimensions[2].height = max(30, _pieces(buyer, sum(_WIDTHS[2:6]))[0][1] * 22 + 6)
    _cell(sheet, 2, 7, period(month), span=3, align="right")
    _cell(sheet, 3, 1, NOTICE, span=4, align="left", size=9, color=_ACCENT)
    _cell(sheet, 3, 5, "납품일 및 AS 출고일 기준    /    단위   원", span=5, align="right", size=9)
    layout = ((1, 2), (3, 1), (4, 2), (6, 2), (8, 2))
    for (col, span), name in zip(layout, ("구분", "건수", "공급가액", "부가세", "합계금액")):
        _cell(sheet, 5, col, name, span=span, bold=True, bg=_LIGHT)
    for idx, summary in enumerate(summaries(rows), 6):
        for (col, span), value in zip(layout, summary):
            _cell(sheet, idx, col, value, span=span, align="center" if col < 4 else "right",
                  bg=_ACCENT if idx == 8 else None, color="FFFFFF" if idx == 8 else _INK,
                  line=True, size=11, bold=idx == 8 or col == 8)
    for col, column in enumerate(HEADERS, 1):
        _cell(sheet, 10, col, column, bold=True, bg=_INK, color="FFFFFF")


def _entry(sheet: Worksheet, idx: int, row: CompletedRow) -> int:
    """분할해서 표시하는 셀은 문서번호로 연결하고 건별 금액은 첫 행에 한 번만 기록한다."""
    details = _pieces(row.description, _WIDTHS[3])
    managers = _pieces(row.manager, _WIDTHS[4])
    for part in range(max(len(details), len(managers))):
        content, lines = details[part] if part < len(details) else ("", 1)
        person, person_lines = managers[part] if part < len(managers) else ("", 1)
        values = (row.day, KINDS[row.kind], row.number, content, person)
        amounts = (row.supply, row.vat, row.total, invoice_label(row)) if part == 0 else (None, None, None, "계속")
        for col, value in enumerate(values + amounts, 1):
            align = "right" if col in (6, 7, 8) else "left" if col == 4 else "center"
            _cell(sheet, idx, col, value, align=align, line=True, bold=col == 8, wrap=col in (4, 5, 9),
                  color=_ACCENT if col in (2, 8) else _INK)
        sheet.row_dimensions[idx].height = max(42, max(lines, person_lines) * 21 + 10)
        idx += 1
    return idx


def month_excel(company_name: str, month: date, rows: list[CompletedRow]) -> bytes:
    """조회한 월의 완료분만 한 시트에 보관하고 제목과 표 머리글은 인쇄할 때마다 표시한다."""
    book = Workbook()
    book.properties.creator = "예시상사"
    sheet = book.active
    sheet.title = "월마감 내역서"
    sheet.sheet_view.showGridLines = False
    sheet.sheet_view.zoomScale = 85
    for col, width in enumerate(_WIDTHS, 1):
        sheet.column_dimensions[get_column_letter(col)].width = width
    _header(sheet, buyer_line(company_name), month, rows)
    idx = 11
    for row in rows:
        idx = _entry(sheet, idx, row)
    if rows:
        sheet.auto_filter.ref = f"A10:I{idx - 1}"
    else:
        _cell(sheet, idx, 1, "이달에 완료된 거래가 없습니다.", span=9)
        sheet.row_dimensions[idx].height = 38
        idx += 1
    sheet.freeze_panes = "D11"
    sheet.print_area = f"A1:I{idx - 1}"
    sheet.print_title_rows = "1:10"
    sheet.page_margins = PageMargins(left=0.35, right=0.35, top=0.34, bottom=0.45, header=0.1, footer=0.2)
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = sheet.ORIENTATION_LANDSCAPE
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.print_options.horizontalCentered = True
    sheet.oddFooter.center.text = "&P / &N"
    output = BytesIO()
    book.save(output)
    return output.getvalue()
