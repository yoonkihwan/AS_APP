"""보관된 매입처용 엑셀에서 실제 표시한 셀만 가져와 인쇄용 PDF를 만든다."""

from io import BytesIO
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.platypus import Spacer

from .documents import PrintPaper
from .models import PurchaseOrder


class OrderPaper(PrintPaper):
    """발행 후 거래처 정보나 단가표가 바뀌어도 보관된 수신처·품목·금액을 유지한다."""

    def build(self, rows: list[tuple]) -> bytes:
        """품목 수가 많으면 다음 쪽에 표 머리글을 반복한다."""
        p = self._paragraph
        header = [
            [p(row[0], bold=True, align=TA_CENTER), p(row[2]), p(row[5], bold=True, align=TA_CENTER), p(row[6])]
            for row in rows[2:6]
        ]
        shade = colors.HexColor("#EFF3F8")
        story = [
            self._table(header, [68, 192, 72, 188], [
                ("BACKGROUND", (0, 0), (0, -1), shade), ("BACKGROUND", (2, 0), (2, -1), shade),
            ]),
            Spacer(1, 15), p(rows[6][0], bold=True, size=12), Spacer(1, 7),
            p(rows[6][5], align=TA_RIGHT, size=8), Spacer(1, 5),
        ]
        # 숨긴 금액은 엑셀의 대시를 유지한다. 원견적이나 내부 매입금액으로 채우지 않는다.
        table = [[p(text, bold=True, align=TA_CENTER) for text in rows[7]]]
        for row in rows[8:-2]:
            cells = []
            for col, value in enumerate(row):
                align = TA_RIGHT if col in (3, 5, 6) else TA_CENTER if col in (0, 4) else TA_LEFT
                cells.append(p(f"{value:,}" if isinstance(value, int) else value, align=align))
            table.append(cells)
        total = rows[-2][6]
        story.extend([
            self._table(table, [32, 86, 117, 44, 38, 69, 82, 52], [
                ("BACKGROUND", (0, 0), (-1, 0), shade),
            ], repeat=1),
            Spacer(1, 9),
            self._table([[p("합계 (VAT 별도)", align=TA_RIGHT, bold=True),
                          p(f"{total:,}" if isinstance(total, int) else total, align=TA_RIGHT, bold=True)]],
                        [388, 132], [("BACKGROUND", (0, 0), (-1, -1), shade)]),
            Spacer(1, 16), p("비고", bold=True), Spacer(1, 5), p(rows[-1][1]),
        ])
        return self._render(story)


def order_pdf(order: PurchaseOrder, original: bytes) -> bytes:
    """지원하는 발주서 서식과 문서번호를 확인한다. 수식 실행과 외부 링크 로드는 하지 않는다."""
    try:
        book = load_workbook(BytesIO(original), read_only=True, data_only=True, keep_links=False)
        try:
            rows = list(book.active.iter_rows(max_col=8, values_only=True))
        finally:
            book.close()
    except (InvalidFileException, BadZipFile, KeyError) as exc:
        raise ValueError("발주서 원본을 읽을 수 없습니다.") from exc
    if (len(rows) < 11 or rows[2][6] != order.number or rows[7][1] != "품명"
            or rows[-2][0] != "합계" or rows[-1][0] != "비고"):
        raise ValueError("발주서 인쇄 서식을 확인하세요. 엑셀 원본을 이용해 주세요.")
    return OrderPaper("발주서", order.number, order.ordered_on).build(rows)
