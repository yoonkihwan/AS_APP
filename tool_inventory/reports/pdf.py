"""재고·선택 이력·기간별 입출고 보고서를 공통 A4 서식으로 출력한다."""

from collections.abc import Iterable
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from django.db.models import QuerySet
from django.http import FileResponse
from django.utils import timezone
from reportlab import platypus
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFError, TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, TableStyle

from as_app.utils.pdf_fonts import register_korean_fonts
from master_data.models import Tool
from tool_inventory.models import Inventory

from .data import (
    StockLine,
    current_stock,
    filename_stem,
    history_lines,
    history_title,
    selected_items,
    stock_lines,
)


def _selected_stock_fonts() -> tuple[str, str]:
    """선택 재고표의 기존 Windows 글꼴을 우선 사용하고 없으면 공용 한글 글꼴을 쓴다."""
    fonts = Path("C:/Windows/Fonts")
    regular, bold = fonts / "malgun.ttf", fonts / "malgunbd.ttf"
    if regular.is_file():
        try:
            pdfmetrics.registerFont(TTFont("Malgun", str(regular)))
            if bold.is_file():
                pdfmetrics.registerFont(TTFont("MalgunBold", str(bold)))
                return "Malgun", "MalgunBold"
            return "Malgun", "Malgun"
        except (OSError, TTFError):
            # 파일이 설치되어도 읽을 수 없다면 한글을 지원하는 프로젝트 글꼴을 사용한다.
            pass
    return register_korean_fonts()


class Report:
    """한글 제목, 인쇄 시각, 표의 여백과 선을 공유하는 A4 보고서다."""

    def __init__(self, title: str, *, dates: str | None = None, period: str = "", selected=False):
        """보고서 유형에 따라 제목·일자·출력시각의 순서와 간격을 유지한다."""
        self.now = timezone.now()
        regular, bold = _selected_stock_fonts() if selected else register_korean_fonts()
        base = getSampleStyleSheet()["Normal"]
        self.normal = ParagraphStyle("Normal", parent=base, fontName=regular, fontSize=9, leading=14)
        self.center = ParagraphStyle("Center", parent=self.normal, alignment=1)
        self.bold = ParagraphStyle("Bold", parent=base, fontName=bold, fontSize=10, leading=14)
        self.header = ParagraphStyle("Header", parent=self.normal, fontName=bold)
        self.center_header = ParagraphStyle("CenterHeader", parent=self.header, alignment=1)
        self.total = ParagraphStyle("Total", parent=self.bold, alignment=1)
        title_style = ParagraphStyle(
            "Title", parent=base, fontName=bold, fontSize=18, alignment=1,
            spaceAfter=15 if period else (5 if dates is not None else 20),
        )
        stamp_style = ParagraphStyle(
            "Date", parent=base, fontName=regular, fontSize=10, textColor=colors.gray,
            alignment=2, spaceAfter=5 if period else 15,
        )
        self.elements = [Paragraph(escape(title), title_style)]
        if dates is not None:
            style = ParagraphStyle("Dates", parent=base, fontName=regular, fontSize=11, alignment=1, spaceAfter=20)
            self.elements.append(Paragraph(f"({dates})", style) if dates else Spacer(1, 15))
        self.elements.append(Paragraph(f"출력일시: {self.now:%Y-%m-%d %H:%M}", stamp_style))
        if period:
            style = ParagraphStyle("Period", parent=base, fontName=regular, fontSize=11, alignment=1, spaceAfter=25)
            self.elements.append(Paragraph(f"조회 기간: {period}", style))

    def add_table(self, data: list, widths: list[int], extra: list) -> None:
        """첫 행은 페이지마다 반복하고 브랜드·합계 등 추가 서식을 적용한다."""
        style = TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f8fafc")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("BOTTOMPADDING", (0, 0), (-1, 0), 8),
            ("TOPPADDING", (0, 0), (-1, 0), 8),
            ("BOTTOMPADDING", (0, 1), (-1, -1), 6),
            ("TOPPADDING", (0, 1), (-1, -1), 6),
            ("LINEBELOW", (0, 0), (-1, 0), 1, colors.HexColor("#94a3b8")),
            ("INNERGRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
            ("BOX", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5e1")),
            *extra,
        ])
        table = platypus.Table(data, colWidths=widths, repeatRows=1)
        table.setStyle(style)
        self.elements.append(table)

    def download(self, filename: str) -> FileResponse:
        """완성한 표를 A4 용지 여백에 맞춰 파일 응답으로 반환한다."""
        buffer = BytesIO()
        document = SimpleDocTemplate(
            buffer, pagesize=A4, rightMargin=30, leftMargin=30, topMargin=40, bottomMargin=40
        )
        document.build(self.elements)
        buffer.seek(0)
        return FileResponse(buffer, as_attachment=True, filename=filename)


def _summary_table(report: Report, lines: Iterable[StockLine]) -> None:
    """브랜드별 품목·수량·시리얼과 전체 장비 합계를 세 열로 구성한다."""
    data = [[
        Paragraph("<b>품목명 (Model)</b>", report.header),
        Paragraph("<b>수량 (Qty)</b>", report.center_header),
        Paragraph("<b>시리얼 내역 (S/N)</b>", report.header),
    ]]
    extra = []
    current_brand = None
    total = 0
    for line in lines:
        if line.brand != current_brand:
            current_brand = line.brand
            index = len(data)
            data.append([Paragraph(f"■ {escape(line.brand)}", report.bold), "", ""])
            extra.extend([
                ("SPAN", (0, index), (-1, index)),
                ("BACKGROUND", (0, index), (-1, index), colors.HexColor("#f1f5f9")),
            ])
        total += line.quantity
        data.append([
            Paragraph(escape(line.model), report.normal),
            Paragraph(str(line.quantity), report.center),
            Paragraph(escape(line.serials), report.normal),
        ])

    last = len(data)
    data.append([
        Paragraph("<b>총합계 (Total)</b>", report.total), Paragraph(f"<b>{total}</b>", report.total), ""
    ])
    extra.extend([
        ("BACKGROUND", (0, last), (-1, last), colors.HexColor("#f8fafc")),
        ("LINEABOVE", (0, last), (-1, last), 1, colors.HexColor("#94a3b8")),
        ("BOTTOMPADDING", (0, last), (-1, last), 8),
        ("TOPPADDING", (0, last), (-1, last), 8),
    ])
    report.add_table(data, [150, 60, 325], extra)


def stock_pdf(queryset: QuerySet | None = None) -> FileResponse:
    """대시보드에서는 전체 재고를, 목록에서는 선택한 품목만 출력한다."""
    # 빈 선택 목록도 전체 조회와 구분하여 의도하지 않은 품목을 출력하지 않는다.
    selected = queryset is not None
    if not selected:
        queryset = current_stock(Tool.objects.all())
    title, stem = ("선택 장비 재고 내역", "선택_재고내역") if selected else ("현재 재고 현황", "재고현황")
    report = Report(title, selected=selected)
    _summary_table(report, stock_lines(queryset))
    return report.download(f"{stem}_{report.now:%Y%m%d_%H%M}.pdf")


def history_pdf(queryset: QuerySet) -> FileResponse:
    """선택한 이력의 대상 날짜와 업체에 맞춰 장비별 내역을 출력한다."""
    items = selected_items(queryset)
    title = history_title(items, "입출고 이력 내역")
    # 전부 출고된 선택이면 출고일, 그 외의 선택이면 입고일을 제목 아래에 나열한다.
    outbound = all(item.status == "출고" for item in items)
    days = {item.release_date if outbound else item.date for item in items}
    dates = ", ".join(sorted(day.isoformat() for day in days if day))
    report = Report(title, dates=dates)
    _summary_table(report, history_lines(items))
    return report.download(f"{filename_stem(title)}_{report.now:%Y%m%d_%H%M}.pdf")


def _period_table(report: Report, items: QuerySet, *, outbound: bool) -> None:
    """해당 기간에 일어난 입고·출고 각각의 날짜와 거래처를 표시한다."""
    label, company = ("출고", "출고처 (Company)") if outbound else ("입고", "입고처 (Supplier)")
    heading = ParagraphStyle(
        "Heading", parent=report.bold, fontSize=13, leading=12,
        textColor=colors.HexColor("#2563eb" if outbound else "#059669"), spaceAfter=10,
    )
    report.elements.append(Paragraph(f"■ {label} 내역 ({len(items)}건)", heading))
    if not items:
        report.elements.append(Paragraph(f"해당 기간 내 {label} 내역이 없습니다.", report.normal))
        return
    data = [[
        Paragraph(f"<b>{label}일</b>", report.center_header),
        Paragraph("<b>품목명 (Model)</b>", report.header),
        Paragraph(f"<b>{company}</b>", report.header),
        Paragraph("<b>시리얼 내역 (S/N)</b>", report.header),
    ]]
    for item in items:
        day = item.release_date if outbound else item.date
        partner = item.release_company if outbound else item.supplier
        data.append([
            Paragraph(day.isoformat(), report.center),
            Paragraph(escape(str(item.tool)), report.normal),
            Paragraph(escape(partner.name) if partner else "-", report.normal),
            Paragraph(escape(item.serial or "-"), report.normal),
        ])
    report.add_table(data, [65, 150, 120, 200], [])


def _parse_date(value: str, default: date) -> date:
    """비어 있거나 잘못된 조회일에는 원래 화면의 기본 날짜를 쓴다."""
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return default


def period_pdf(start: str, end: str) -> FileResponse:
    """조회 기간 양 끝 날짜를 포함해 입고와 출고 이력을 별도 표로 출력한다."""
    today = date.today()
    first = _parse_date(start, today.replace(day=1))
    last = _parse_date(end, today)
    report = Report("입출고 이력 보고서", period=f"{first} ~ {last}")
    # 지금은 출고된 장비도 조회 기간 안에 입고됐다면 입고 내역에 남는다.
    items = Inventory.objects.select_related("tool__brand")
    inbound = items.filter(date__range=(first, last)).select_related("supplier").order_by("date", "tool__model_name")
    outbound = (
        items.filter(status="출고", release_date__range=(first, last))
        .select_related("release_company").order_by("release_date", "tool__model_name")
    )
    _period_table(report, inbound, outbound=False)
    report.elements.append(Spacer(1, 30))
    _period_table(report, outbound, outbound=True)
    return report.download(f"기간별_입출고이력_{first:%Y%m%d}_{last:%Y%m%d}_{report.now:%H%M}.pdf")
