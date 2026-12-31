"""납품 완료와 AS 출고 내역을 한 업체의 월마감 PDF 또는 엑셀로 출력한다."""

from datetime import date
from io import BytesIO

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.textsplit import wordSplit
from reportlab.pdfgen.canvas import Canvas

from as_app.utils.pdf_fonts import register_korean_fonts

from .closing_documents_common import (
    HEADERS, KINDS, NOTICE, buyer_line, clean, invoice_label, period, summaries,
)
from .completed import CompletedRow
from .closing_documents_excel import month_excel

__all__ = ["month_excel", "month_pdf"]

_PAGE = landscape(A4)
_WIDTHS = (47, 40, 91, 198, 74, 82, 74, 87, 77)
_WIDTH = sum(_WIDTHS)
_LEFT = (_PAGE[0] - _WIDTH) / 2
_RIGHT = _LEFT + _WIDTH
_INK = HexColor("#192943")
_ACCENT = HexColor("#244D75")
_DUST = HexColor("#576A82")
_RULE = HexColor("#C5D1DE")
_LIGHT = HexColor("#EFF3F8")
_WHITE = HexColor("#FFFFFF")
_LEADING = 12
_SYMBOLS = str.maketrans({"㈜": "(주)", "μ": "µ", "㎡": "m²", "℃": "°C", "　": " "})


class _MonthlyPaper:
    """A4 가로 용지에 금액을 한 번만 표시하고 긴 수리·납품 내역은 다음 장에 이어 쓴다."""

    def __init__(self, company: str, month: date, rows: list[CompletedRow]):
        """제목, 공급받는 업체와 원 단위 합계를 준비한다."""
        self.month = month
        self.rows = rows
        self.out = BytesIO()
        self.canvas = Canvas(self.out, pagesize=_PAGE)
        self.canvas.setTitle(f"{month:%Y년 %m월} 월마감 내역서")
        self.canvas.setAuthor("예시상사")
        self.regular, self.bold = register_korean_fonts()
        self.company = self._wrap(buyer_line(company), _WIDTH - 210, 12, self.bold)

    def _wrap(self, value: str, width: float, size=9, font=None) -> list[str]:
        """실제 한글 글꼴 폭으로 줄을 나눈다. 입력한 태그는 일반 텍스트로 그린다."""
        lines = []
        value = clean(value).translate(_SYMBOLS).expandtabs(2)
        for line in value.split("\n"):
            lines.extend(part for _, part in wordSplit(line, width, font or self.regular, size))
        return lines or ["—"]

    def _text(self, x: float, y: float, value: str, size=9, *, color=_INK, bold=False,
              align="left", limit=0) -> None:
        """고액의 숫자는 줄을 자르지 않고 필요한 만큼 글자 크기를 조정한다."""
        font = self.bold if bold else self.regular
        if limit and value:
            size *= min(1, limit / max(1, self.canvas.stringWidth(value, font, size)))
        self.canvas.setFillColor(color)
        self.canvas.setFont(font, size)
        draw = {"left": self.canvas.drawString, "center": self.canvas.drawCentredString,
                "right": self.canvas.drawRightString}
        draw[align](x, y, value)

    def _rule(self, y: float, color=_RULE, width=0.5) -> None:
        """월마감 표 안에 가로 구분선을 넣는다."""
        self.canvas.setStrokeColor(color)
        self.canvas.setLineWidth(width)
        self.canvas.line(_LEFT, y, _RIGHT, y)

    def _summary(self, y: float) -> None:
        """납품과 AS를 나란히 비교할 수 있게 하고 오른쪽에 월 합계를 강조한다."""
        width = (_WIDTH - 16) / 3
        for index, group in enumerate(summaries(self.rows)):
            x = _LEFT + (width + 8) * index
            fg, secondary, bg = (_WHITE, _LIGHT, _ACCENT) if index == 2 else (_INK, _DUST, _LIGHT)
            self.canvas.setFillColor(bg)
            self.canvas.roundRect(x, y - 59, width, 59, 4, fill=1, stroke=0)
            self._text(x + 12, y - 22, f"{group.label}   {group.count:,}건", 10, bold=True,
                       color=fg, limit=88)
            self._text(x + width - 12, y - 23, f"{group.total:,}원", 15, align="right",
                       bold=True, color=fg, limit=width - 116)
            detail = f"공급가액   {group.supply:,}      /      부가세   {group.vat:,}"
            self._text(x + 12, y - 43, detail, color=secondary, limit=width - 24)

    def _page(self) -> None:
        """모든 페이지에 거래처, 기간, 열 이름과 검토용 표기를 남긴다."""
        number = self.canvas.getPageNumber()
        y = _PAGE[1] - 43
        self._text(_LEFT, y, "월마감 내역서", size=22, bold=True)
        self._text(_RIGHT, y, f"{self.month:%Y년 %m월}", size=17, bold=True, color=_ACCENT, align="right")
        self._rule(y - 13, _ACCENT, 1.5)
        self._text(_LEFT, y - 35, "수신", bold=True, color=_DUST)
        for index, line in enumerate(self.company):
            self._text(_LEFT + 33, y - 36 - index * 16, line, 12, bold=True)
        self._text(_RIGHT, y - 35, period(self.month), align="right", color=_DUST)
        y -= 52 + 16 * (len(self.company) - 1)
        if number == 1:
            self._summary(y)
            y -= 77
        self._text(_LEFT, y - 5, "완료 내역" if number == 1 else "완료 내역   ·   계속", 11, bold=True)
        self._text(_RIGHT, y - 5, "납품일 및 AS 출고일 기준    /    단위   원", align="right", color=_DUST)
        y -= 14
        self.canvas.setFillColor(_INK)
        self.canvas.rect(_LEFT, y - 24, _WIDTH, 24, fill=1, stroke=0)
        x = _LEFT
        for width, header in zip(_WIDTHS, HEADERS):
            self._text(x + width / 2, y - 15, header, align="center", color=_WHITE, bold=True)
            x += width
        self.y = y - 24
        self.top = self.y
        self._rule(40)
        self._text(_LEFT, 23, NOTICE, color=_DUST)
        self._text(_RIGHT, 23, f"{number} 쪽", align="right", bold=True, color=_ACCENT)

    def _draw_lines(self, cells: list[list[str]], offset: int, count: int) -> None:
        """한 페이지에 들어가는 행 일부를 그린다. 이어지는 부분에 금액을 반복하지 않는다."""
        x = _LEFT
        for col, (width, cell) in enumerate(zip(_WIDTHS, cells)):
            align = "right" if col in (5, 6, 7) else "left" if col == 3 else "center"
            start = {"right": x + width - 6, "left": x + 6, "center": x + width / 2}[align]
            lines = cell[offset:offset + count]
            if offset and col == 1:
                lines = ["계속"]
            for j, line in enumerate(lines):
                self._text(start, self.y - 16 - j * _LEADING, line, align=align, limit=width - 12,
                           color=_ACCENT if col in (1, 7) else _INK, bold=col in (1, 7))
            x += width
        self.y -= count * _LEADING + 12
        self._rule(self.y)

    def _entry(self, row: CompletedRow) -> None:
        """일반 행은 한 장에 유지하고 한 페이지를 넘는 내용만 나누어 표시한다."""
        cells = [
            [row.day.strftime("%m.%d")], [KINDS[row.kind]], self._wrap(row.number, _WIDTHS[2] - 12),
            self._wrap(row.description, _WIDTHS[3] - 12), self._wrap(row.manager, _WIDTHS[4] - 12),
            [f"{row.supply:,}"], [f"{row.vat:,}"], [f"{row.total:,}"], invoice_label(row).splitlines(),
        ]
        offset, count = 0, max(map(len, cells))
        while offset < count:
            capacity = int((self.y - 58) // _LEADING)
            if count - offset > capacity and self.y != self.top:
                self.canvas.showPage()
                self._page()
                continue
            if capacity < 1:
                raise ValueError("상호 길이를 확인하세요. 월마감 내역서에 본문을 인쇄할 공간이 부족합니다.")
            take = min(count - offset, capacity)
            self._draw_lines(cells, offset, take)
            offset += take

    def build(self) -> bytes:
        """확인 내역을 완료일순으로 인쇄하고 출력 처리 중에는 원본에 쓰지 않는다."""
        self._page()
        if not self.rows:
            self._text(_LEFT + _WIDTH / 2, self.y - 25, "이달에 완료된 거래가 없습니다.", align="center")
        for row in self.rows:
            self._entry(row)
        self.canvas.save()
        return self.out.getvalue()


def month_pdf(company_name: str, month: date, rows: list[CompletedRow]) -> bytes:
    """조회한 한 업체, 한 달의 납품·AS 완료 건만 월마감 PDF로 반환한다."""
    return _MonthlyPaper(company_name, month, rows).build()
