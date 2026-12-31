"""발주서 한 건의 외부 전달용 엑셀과 견적별 발주서 묶음을 만든다."""

from io import BytesIO
from math import ceil
from typing import TYPE_CHECKING
from unicodedata import east_asian_width
from zipfile import ZipFile, ZIP_DEFLATED

from django.db.models import prefetch_related_objects
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.properties import PageSetupProperties

if TYPE_CHECKING:
    from .models import PurchaseOrder, Quote


_WIDTHS = (9, 19, 32, 12, 10, 17, 19, 11)
_INK = "192943"
_LIGHT = "EFF3F8"
_RULE = Side(style="thin", color="A5B1C2")
_BORDER = Border(left=_RULE, top=_RULE, right=_RULE, bottom=_RULE)


def _height(text: str, width: int) -> float:
    """한글 폭과 개행을 고려해 긴 품명이나 비고도 인쇄 영역 안에서 줄바꿈한다."""
    lines = 0
    for line in text.splitlines():
        size = sum(2 if east_asian_width(ch) in "WFA" else 1 for ch in line)
        lines += max(1, ceil(size / (width * 0.8)))
    return min(405, max(27, lines * 16 + 8))


def _write(sheet, row, col, value, *, span=1, align="left", label=False, frame=True):
    """품번과 숫자 형식의 문자열을 보존하고 입력값을 수식으로 실행하지 않는다."""
    cell = sheet.cell(row, col)
    # 엑셀은 15자리를 초과하는 숫자를 반올림하므로 큰 금액만 원문으로 보존한다.
    if isinstance(value, int) and value < 10**15:
        cell.value = value
        cell.number_format = "#,##0"
    else:
        # 사용자 입력이 '='로 시작해도 OOXML에 문자열로 기록한다.
        text = ILLEGAL_CHARACTERS_RE.sub("", str(value or ""))
        cell.value = text
        cell.data_type = "s"
        height = _height(text, sum(_WIDTHS[col - 1:col - 1 + span]))
        dims = sheet.row_dimensions[row]
        dims.height = max(dims.height or 0, height)
    cell.font = Font(name="맑은 고딕", size=10, bold=label, color=_INK)
    cell.alignment = Alignment(
        horizontal=align, vertical="center", wrap_text=True, indent=int(frame and align != "center"),
    )
    if frame:
        cell.border = _BORDER
    if label and frame:
        cell.fill = PatternFill("solid", fgColor=_LIGHT)
    # 병합 전 첫 칸에 테두리를 설정해야 병합 마지막 칸까지 인쇄된다.
    if span > 1:
        sheet.merge_cells(start_row=row, end_row=row, start_column=col, end_column=col + span - 1)
    return cell


def _header(sheet, order: "PurchaseOrder", subject: str) -> None:
    """수신처와 납기 등 실제 발주서에 저장한 공급사 전용 정보만 표시한다."""
    title = _write(sheet, 1, 1, "발 주 서", span=8, align="center", frame=False)
    title.font = Font(name="맑은 고딕", size=20, bold=True, color=_INK)
    sheet.row_dimensions[1].height = 44
    _write(sheet, 2, 1, "검토용   ·   실제 거래에 사용할 수 없습니다.",
           span=8, align="right", label=True, frame=False)
    fields = [
        ("수신", order.supplier_name + " 귀중", "발주번호", order.number),
        ("담당자", order.contact, "발주일", order.ordered_on.isoformat()),
        ("납품 장소", order.place, "납품 요청일", order.expected_on.isoformat() if order.expected_on else ""),
        ("지불조건", order.terms, "발주처", "예시상사 구매팀"),
    ]
    for row, (label, content, info, value) in enumerate(fields, 3):
        _write(sheet, row, 1, label, span=2, label=True, align="center")
        _write(sheet, row, 3, content, span=3)
        _write(sheet, row, 6, info, label=True, align="center")
        _write(sheet, row, 7, value, span=2)
    _write(sheet, 7, 1, f"제목   {subject} 구매 요청", span=5, frame=False)
    _write(sheet, 7, 6, "금액 단위   원   /   VAT 별도", span=3, align="right", frame=False)
    for col, name in enumerate(("순번", "품명", "모델 / 규격", "수량", "단위", "단가", "금액", "비고"), 1):
        _write(sheet, 8, col, name, align="center", label=True)


def order_excel(order: "PurchaseOrder") -> bytes:
    """한 매입처만 포함하며 금액 미표시 시 파일 안에 가격 자체를 기록하지 않는다."""
    book = Workbook()
    sheet = book.active
    sheet.title = "발주서"
    sheet.sheet_view.showGridLines = False
    for col, width in enumerate(_WIDTHS, 1):
        sheet.column_dimensions[get_column_letter(col)].width = width

    prefetch_related_objects([order], "lines__quote_line")
    lines = sorted(order.lines.all(), key=lambda line: line.pk)
    # 발주 제목은 매출처 견적 제목을 복사하지 않고 이 공급사에 주문한 품목만으로 구성한다.
    subject = lines[0].quote_line.name if lines else "물품"
    if len(lines) > 1:
        subject += f" 외 {len(lines) - 1}건"
    _header(sheet, order, subject)
    # 미등록 가격을 0원으로 합산하지 않도록 불완전한 발주서는 총액을 표시하지 않는다.
    show_total = order.show_price and all(line.price is not None for line in lines)
    for index, line in enumerate(lines, 1):
        source = line.quote_line
        model = " · ".join(part for part in (line.supplier_code, source.spec) if part)
        show = order.show_price and line.price is not None
        data = [
            index, source.name, model, line.quantity, source.unit,
            line.price if show else "—", line.amount if show else "—", "",
        ]
        for col, value in enumerate(data, 1):
            align = "right" if col in (4, 6, 7) else "left" if col in (2, 3) else "center"
            _write(sheet, 8 + index, col, value, align=align)

    end = 9 + len(lines)
    _write(sheet, end, 1, "합계", span=6, align="right", label=True)
    _write(sheet, end, 7, sum(line.amount for line in lines) if show_total else "—",
           align="right", label=True)
    _write(sheet, end, 8, "", label=True)
    _write(sheet, end + 1, 1, "비고", label=True, align="center")
    _write(sheet, end + 1, 2, order.memo, span=7)

    sheet.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.print_area = f"A1:H{end + 1}"
    sheet.print_title_rows = "1:8"
    sheet.print_options.horizontalCentered = True
    sheet.oddFooter.center.text = "&P / &N"
    output = BytesIO()
    book.save(output)
    return output.getvalue()


def orders_zip(quote: "Quote", *, render=order_excel) -> bytes:
    """해당 견적의 발주서를 서버가 지정한 문서번호별 파일로 분리해 내려준다."""
    prefetch_related_objects([quote], "orders__lines__quote_line")
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for order in quote.orders.all():
            if not order.cancelled_at:
                archive.writestr(f"{order.number}.xlsx", render(order))
    return output.getvalue()
