"""납품 서류 출력을 제공한다. 다운로드는 발행·발송·납품 상태를 변경하지 않는다."""

from dataclasses import dataclass
from io import BytesIO
from typing import TYPE_CHECKING
from xml.sax.saxutils import escape

from django.db.models import prefetch_related_objects
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, SimpleDocTemplate, Table

from as_app.utils.estimate_form import sales_estimate
from as_app.utils.pdf_fonts import register_korean_fonts
from as_app.utils.statement_form import statement_form

from .documents_excel import order_excel, orders_zip
from .models import SalesAmounts

if TYPE_CHECKING:
    from .models import Quote, Statement, StatementLine

__all__ = ["quote_pdf", "statement_pdf", "statement_preview_pdf", "order_excel", "orders_zip"]

_WIDTH = 520
_INK = colors.HexColor("#192943")
_RULE = colors.HexColor("#A5B1C2")
_LIGHT = colors.HexColor("#EFF3F8")
_ACCENT = colors.HexColor("#244D75")
# 나눔고딕에 없는 상호·규격 기호만 동일한 의미의 표기로 바꾼다.
_SYMBOLS = str.maketrans({"㈜": "(주)", "μ": "µ", "㎡": "m²", "℃": "°C", "　": " "})


def _date(value) -> str:
    """번호와 구분하기 쉬운 작성일·예정일 표기를 만든다."""
    return value.strftime("%Y년 %m월 %d일") if value else "—"


class PrintPaper:
    """엑셀 발주서의 인쇄용 PDF에 머리글과 페이지 표시를 제공한다."""

    def __init__(self, title: str, number: str, written_on, *, preview=False):
        """매 페이지에 표시할 제목, 문서번호, 작성일과 한글 글꼴을 정한다."""
        self.title = title
        self.number = number
        self.written_on = written_on
        self.preview = preview
        self.regular, self.bold = register_korean_fonts()

    def _paragraph(self, value, *, bold=False, align=TA_LEFT, size=9) -> Paragraph:
        """사용자 입력의 태그를 무효화하고 실제 개행과 한글 줄바꿈은 유지한다."""
        text = str(value if value is not None else "").translate(_SYMBOLS)
        markup = "<br/>".join(escape(line) for line in text.splitlines())
        return Paragraph(markup or "—", ParagraphStyle(
            "납품", fontName=self.bold if bold else self.regular, fontSize=size,
            leading=size + 4, alignment=align, wordWrap="CJK", textColor=_INK,
        ))

    def _page(self, canvas, doc) -> None:
        """여러 장으로 넘어가도 문서 종류와 검토용 표시를 식별할 수 있게 한다."""
        left = (A4[0] - _WIDTH) / 2
        right = left + _WIDTH
        top = A4[1] - 45
        canvas.saveState()
        canvas.setFillColor(_INK)
        canvas.setFont(self.bold, 23)
        canvas.drawString(left, top - 10, self.title)
        canvas.setFont(self.bold, 10)
        if self.preview:
            # 여러 장 중 한 장만 출력해도 발행 원본과 혼동하지 않도록 표시한다.
            canvas.setFillColor(colors.HexColor("#A0470A"))
            canvas.drawString(left + 153, top - 7, "미리보기 · 미발행")
            canvas.setFillColor(_INK)
        canvas.drawRightString(right, top + 3, self.number)
        canvas.setFont(self.regular, 9)
        canvas.drawRightString(right, top - 13, "작성일    " + _date(self.written_on))
        canvas.setStrokeColor(_ACCENT)
        canvas.setLineWidth(1.5)
        canvas.line(left, top - 26, right, top - 26)
        canvas.setLineWidth(0.6)
        canvas.setStrokeColor(_RULE)
        canvas.line(left, 46, right, 46)
        canvas.setFillColor(_ACCENT)
        canvas.setFont(self.bold, 9)
        canvas.drawString(left, 28, "검토용   |   예시상사   ·   실제 거래에 사용할 수 없습니다.")
        canvas.drawRightString(right, 28, f"{doc.page} 쪽")
        canvas.restoreState()

    @staticmethod
    def _table(rows, widths, commands=(), repeat=0) -> Table:
        """A4 인쇄 영역을 맞추고 품목이 많을 때 열 제목을 반복한다."""
        style = [
            ("GRID", (0, 0), (-1, -1), 0.5, _RULE),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            *commands,
        ]
        return Table(rows, colWidths=widths, style=style, repeatRows=repeat, splitInRow=1)

    def _render(self, story) -> bytes:
        """업무별로 구성한 내용을 매 페이지 머리글과 함께 출력한다."""
        out = BytesIO()
        doc = SimpleDocTemplate(
            out, pagesize=A4, leftMargin=30, rightMargin=30, topMargin=82, bottomMargin=55,
            title=f"{self.title} {self.number}", author="예시상사",
        )
        doc.build(story, onFirstPage=self._page, onLaterPages=self._page)
        return out.getvalue()


def quote_pdf(quote: "Quote", *, preview: bool = False) -> bytes:
    """저장된 견적의 수량과 판매단가로 고객사 견적서를 만든다."""
    prefetch_related_objects([quote], "lines")
    return sales_estimate(quote, preview=preview)


@dataclass
class _PendingStatement(SalesAmounts):
    """발행 전 선택 수량으로만 공급가액을 계산하고 세액과 합계는 명세서와 같은 규칙을 쓴다."""

    department: str
    memo: str
    lines: list["StatementLine"]

    @property
    def subtotal(self) -> int:
        """저장되지 않은 명세서의 수량과 원견적 판매단가로 품목 금액을 합산한다."""
        return sum(line.amount for line in self.lines)


def statement_preview_pdf(statement: "Statement", lines: list["StatementLine"]) -> bytes:
    """아직 번호가 없는 명세서를 실제 발행본 양식으로만 검토한다."""
    document = _PendingStatement(statement.department, statement.memo, lines)
    return statement_form(
        "발행 시 번호 부여", statement.issued_on, document, statement.quote,
        ((line, line.quote_line) for line in lines), preview=True,
    )


def statement_pdf(statement: "Statement") -> bytes:
    """이번 납품분만 포함하고 매입 및 원견적의 비고는 제외한다."""
    prefetch_related_objects([statement], "lines__quote_line")
    lines = sorted(statement.lines.all(), key=lambda line: line.pk)
    return statement_form(
        statement.number, statement.issued_on, statement, statement.quote, ((line, line.quote_line) for line in lines),
    )
