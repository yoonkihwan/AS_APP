"""원본 인쇄본과 같은 포인트 좌표로 견적서와 거래명세서를 그리는 공통 도구."""

from io import BytesIO
from pathlib import Path
from typing import NamedTuple

from django.conf import settings
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from .form_zones import FIXED
from .pdf_fonts import register_korean_fonts

# 좌측 위에서 재는 A4 인쇄 좌표다. 원본 문서 전체나 이전 거래 행을 배경에 넣지 않는다.
WIDTH, HEIGHT = 595.32, 841.92
SYMBOLS = str.maketrans({"㈜": "(주)", "μ": "µ", "㎡": "m²", "℃": "°C", "　": " ", "㎜": "mm", "㎏": "kg"})


def review_forms_enabled() -> bool:
    """담당자가 회사 양식을 지정한 검토 환경에서만 보관본과 현재 양식을 함께 제공한다."""
    return bool(getattr(settings, "DELIVERY_REVIEW", False) and settings.SALES_FORM_DIR)


class Row(NamedTuple):
    """인쇄할 여섯 열이며 단가와 금액은 서버의 거래 기록에서만 채운다."""

    name: str
    model: str = ""
    quantity: str = ""
    price: str = ""
    amount: str = ""
    note: str = ""


def printable(value) -> str:
    """서식 명령으로 해석하지 않고 제어문자를 제외한 글자만 인쇄한다."""
    return "".join(c for c in str(value if value is not None else "").translate(SYMBOLS) if c.isprintable())


def wrapped(text: str, font: str, width: float, size: float) -> list[str]:
    """메모와 긴 규격을 글자 폭으로 나누고 사용자가 입력한 줄바꿈도 보존한다."""
    lines = []
    for section in str(text or "").splitlines():
        row, used = "", 0
        for char in printable(section):
            extent = stringWidth(char, font, size)
            if row and used + extent > width:
                lines.append(row)
                row, used = "", 0
            row += char
            used += extent
        lines.append(row)
    return lines


class Sheet:
    """고정 양식과 거래별 문자, 표, 페이지 표시를 결합한다."""

    def __init__(self, title: str, number: str, *, preview=False):
        """허가된 고정 양식의 경로만 사용하고 테스트 환경에서는 빈 서식을 그린다."""
        self.font, self.bold = register_korean_fonts()
        self.number = number
        self.preview = preview
        self.stream = BytesIO()
        self.pdf = Canvas(self.stream, pagesize=(WIDTH, HEIGHT), pageCompression=1)
        self.pdf.setTitle(f"{title} {number}")
        self.pdf.setAuthor("AS_APP")
        self.folder = Path(settings.SALES_FORM_DIR) if settings.SALES_FORM_DIR else None

    def fixed(self, name: str) -> bool:
        """지정한 회사 양식이 손상되면 예시 공급자와 섞어 발행하지 않고 중단한다."""
        if not self.folder:
            return False
        left, top, right, bottom = FIXED[name]
        self.pdf.drawImage(str(self.folder / f"{name}.png"), left, HEIGHT - bottom, right-left, bottom-top)
        return True

    def text(self, value, left, right, baseline, size=10, align="center", bold=False) -> None:
        """가로 폭이 좁은 셀에만 장평을 조절한다. 표의 인접 칸이나 경계선을 침범하지 않는다."""
        text = printable(value)
        if not text:
            return
        font = self.bold if bold else self.font
        length = stringWidth(text, font, size)
        space = right - left
        width = min(length, space)
        offset = {"center": (space-width)/2, "left": 0, "right": space-width}[align]
        obj = self.pdf.beginText(left + offset, HEIGHT - baseline)
        obj.setFont(font, size)
        obj.setHorizScale(100 * width / length if length else 100)
        obj.textOut(text)
        self.pdf.drawText(obj)

    def rule(self, x1, y1, x2, y2, weight=0.5) -> None:
        """화면과 같은 위쪽 기준 좌표를 PDF의 아래쪽 원점으로 바꾼다."""
        self.pdf.setLineWidth(weight)
        self.pdf.line(x1, HEIGHT-y1, x2, HEIGHT-y2)

    def box(self, left, top, right, bottom, weight=0.75) -> None:
        """정해진 서식의 테두리를 그린다."""
        self.pdf.setLineWidth(weight)
        self.pdf.rect(left, HEIGHT-bottom, right-left, bottom-top)

    def cell_rows(self, row: Row, edges: tuple, size: float) -> list[Row]:
        """긴 품명·모델·비고에 연속 행을 배정하되 수량과 금액은 첫 행에만 둔다."""
        cells = []
        for i, value in enumerate(row):
            width = edges[i+1]-edges[i]-5
            if i in (2, 3, 4) or stringWidth(printable(value), self.font, size) <= width*1.28:
                cells.append([value])
            else:
                cells.append(wrapped(value, self.font, width, size*0.9))
        return [Row(*(col[i] if i < len(col) else "" for col in cells)) for i in range(max(map(len, cells)))]

    def detail(self, row: Row, edges: tuple, baseline: float, size: float) -> None:
        """수량을 가운데에, 금액은 우측에 맞춘다."""
        for index, value in enumerate(row):
            align = ("left", "center", "center", "right", "right", "left")[index]
            pad = 6 if align == "right" else 2
            self.text(value, edges[index]+2, edges[index+1]-pad, baseline, size, align)

    def finish_page(self, index: int, count: int, *, reference="", review=True) -> None:
        """각 장의 여백에 미리보기 여부와 검토용 표시를 남긴다."""
        labels = [self.number]
        if review:
            labels.append("검토용")
        if self.preview:
            labels.append("미리보기 · 미발행")
        if reference:
            labels.append(reference)
        if count > 1:
            labels.append(f"{index} / {count}")
        self.text("   ·   ".join(filter(None, labels)), 25, 570, 822, 8.5)
        self.pdf.showPage()

    def finish(self) -> bytes:
        """모든 페이지가 생성된 뒤에만 보관할 바이트를 반환한다."""
        self.pdf.save()
        return self.stream.getvalue()


def paginate(blocks: list, capacity: int, tail: list) -> list[list]:
    """한 품목을 가능하면 나누지 않고 합계가 마지막 장의 품목과 함께 남도록 배치한다."""
    pages, page = [], []
    for index, block in enumerate(blocks):
        need = len(block) + (len(tail) if index == len(blocks)-1 else 0)
        if page and len(page) + need > capacity:
            pages.append(page)
            page = []
        page.extend(block)
        while len(page) > capacity:
            pages.append(page[:capacity])
            page = page[capacity:]
    if len(page) + len(tail) > capacity:
        pages.append(page)
        page = []
    pages.append(page + tail)
    return pages
