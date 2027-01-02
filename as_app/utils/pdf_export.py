"""편집한 AS 견적 내역을 한글 PDF로 출력한다."""

import os
import io
from django.conf import settings
from django.utils import timezone
from xml.sax.saxutils import escape
from reportlab.lib.pagesizes import A4
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image, PageBreak
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_RIGHT, TA_LEFT
from reportlab.lib import colors
from as_app.utils.pdf_fonts import register_korean_fonts

# ── 이미지 경로 ──
BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
IMG_DIR = os.path.join(BASE_DIR, "견적서", "이미지")
LOGO_AUTOPOP = os.path.join(IMG_DIR, "AUTOPOP 로고.png")
LOGO_YOKOTA_APEX = os.path.join(IMG_DIR, "YOKOTA,APEX 로고.png")
STAMP_IMG = os.path.join(IMG_DIR, "회사직인.png")


def _plain_text(value):
    """편집 필드에 입력한 기호나 태그를 PDF 서식 명령으로 해석하지 않도록 한다."""
    return escape(str(value)) if value is not None else ""


def _safe_image(path, width=None, height=None):
    """이미지 파일이 존재하면 Image 객체 반환, 없으면 빈 문자열"""
    if os.path.exists(path):
        kwargs = {}
        if width:
            kwargs['width'] = width
        if height:
            kwargs['height'] = height
        return Image(path, **kwargs)
    return ""


def _amount(value) -> int:
    """기존 양식에 맞춰 비어 있거나 숫자가 아닌 합계를 0원으로 표시한다."""
    try:
        return int(value)
    except (ValueError, TypeError):
        return 0


class EstimatePage:
    """한 견적서 안에서 글꼴과 인쇄 서식을 공유한다."""

    page_width = A4[0] - 50  # 좌우 여백 각 25포인트

    def __init__(self):
        """제목·본문·품목표가 사용할 한글 글꼴과 정렬을 준비한다."""
        self.review = getattr(settings, "DELIVERY_REVIEW", False)
        self.font_name, bold = register_korean_fonts()
        base = getSampleStyleSheet()["Normal"]

        def style(name, size, leading, alignment=TA_LEFT, font=None, **options):
            """글자 크기와 줄 높이를 제외한 기본 서식을 통일한다."""
            return ParagraphStyle(
                name, parent=base, fontName=font or self.font_name, fontSize=size,
                leading=leading, alignment=alignment, **options,
            )

        self.title_style = style("TitleStyle", 26, 32, TA_CENTER, bold, spaceAfter=8)
        self.company_large_style = style("CompanyLarge", 20, 26, TA_RIGHT, bold)
        self.info_style = style("InfoStyle", 10, 14)
        self.info_right_style = style("InfoRight", 10, 14)
        self.note_style = style("NoteStyle", 9, 13)
        self.cell_style = style("CellStyle", 9, 12)
        self.cell_center = style("CellCenter", 9, 12, TA_CENTER)
        self.cell_right = style("CellRight", 9, 12, TA_RIGHT)
        self.header_style = style("HeaderStyle", 10, 13, TA_CENTER, bold)

    def build(self, data: dict) -> list:
        """편집한 한 건을 수신 정보·품목 명세·특기사항 순으로 배치한다."""
        model_name = _plain_text(data.get("model_name", "품목미정"))
        elements = []
        self._header(elements, model_name, _plain_text(data.get("company_name", "업체미정")))
        if data.get("number"):
            elements.append(Paragraph(_plain_text(data["number"]), self.note_style))
        if data.get("is_free"):
            elements.append(Paragraph("전액 무상 수리 · 청구액 0원", self.header_style))
        elements.append(self._items(model_name, data))
        self._notes(elements)
        return elements

    def _header(self, elements: list, model_name: str, company_name: str) -> None:
        """견적일, 수신처와 공급자 정보 및 저장소에 있는 직인·로고를 배치한다."""
        today = timezone.localdate()

        if self.review:
            # 검토본에 공급자의 실제 연락처·직인·계약 조건이 노출되지 않게 한다.
            elements.extend([
                Paragraph("수리 견적서", self.title_style),
                Paragraph("검토용 · 예시상사 · 실제 거래에 사용할 수 없습니다.", self.header_style),
                Spacer(1, 12),
                Paragraph(f"{company_name} 귀중", self.info_style),
                Paragraph(f"견적일 {today}　·　유효기간 30일", self.info_style),
                Paragraph(f"{model_name} 수리비 견적", self.info_style),
                Spacer(1, 8),
            ])
            return

        # 1. 見 積 書 제목
        elements.append(Paragraph("<u>見    積    書</u>", self.title_style))
        elements.append(Spacer(1, 6))

        # 2. 업체명 귀중 + 청호이엔지 (+ 직인)
        stamp = _safe_image(STAMP_IMG, width=55, height=55)

        company_row = Table(
            [[
                Paragraph(f"<b>{company_name}</b>    귀중", self.info_style),
                Paragraph("<b>청 호 이 엔 지</b>", self.company_large_style),
                stamp if stamp else "",
            ]],
            colWidths=[self.page_width * 0.40, self.page_width * 0.42, self.page_width * 0.18],
        )
        company_row.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (2, 0), (2, 0), 'CENTER'),
        ]))
        elements.append(company_row)
        elements.append(Spacer(1, 4))

        # 3. 좌측: 발신 정보 / 우측: 수신 정보
        left_lines = [
            "금    액 : ",
            "납품기일 :   발주후      90 일",
            "지불조건 : ",
            "유효기간 :               30 일",
            f"견적일자 : {today.year} 년   {today.month:02d} 월   {today.day:02d} 일",
            f"제    목 : {model_name} 수리비 견적",
        ]
        right_lines = [
            "주소 : 울산광역시 북구 호수2로 7-1(호계동)",
            "Tel. (052) 988-0776    fax. 988-0775",
            "M. 010-2577-0776",
            "Mail. tooleng@naver.com",
            "",
            "",
        ]

        info_data = []
        for l_text, r_text in zip(left_lines, right_lines):
            info_data.append([
                Paragraph(l_text, self.info_style),
                Paragraph(r_text, self.info_right_style),
            ])

        info_table = Table(info_data, colWidths=[self.page_width * 0.50, self.page_width * 0.50])
        info_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 1),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 1),
        ]))
        elements.append(info_table)
        elements.append(Spacer(1, 6))

        # 4. 브랜드 로고 영역
        autopop = _safe_image(LOGO_AUTOPOP, width=80, height=30)
        yokota_apex = _safe_image(LOGO_YOKOTA_APEX, width=160, height=30)

        if autopop or yokota_apex:
            logo_row = Table(
                [["", autopop if autopop else "", yokota_apex if yokota_apex else ""]],
                colWidths=[self.page_width * 0.40, 90, 170],
            )
            logo_row.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('ALIGN', (1, 0), (-1, 0), 'CENTER'),
            ]))
            elements.append(logo_row)
            elements.append(Spacer(1, 6))

    def _items(self, model_name: str, data: dict) -> Table:
        """편집한 부품·공임과 합계, 최종 네고가, VAT 별도 문구를 출력한다."""
        sn = _plain_text(data.get("serial_number", ""))
        parts = data.get("parts", [])
        total_price = _amount(data.get("total_price"))
        nego_price = _amount(data.get("nego_price"))
        col_widths = [155, 95, 35, 75, 85, 85]
        # 5-1) 헤더
        table_data = [[
            Paragraph("Description", self.header_style),
            Paragraph("Model", self.header_style),
            Paragraph("Qty", self.header_style),
            Paragraph("Unit price", self.header_style),
            Paragraph("Amount", self.header_style),
            Paragraph("Remark", self.header_style),
        ]]

        # 5-2) 대표 품목줄 (전체 span)
        sn_label = f"(Ser.No.{sn})" if sn else ""
        title_row_text = f"{model_name} 수리비{sn_label}"
        table_data.append([
            Paragraph(f"<b>{title_row_text}</b>", self.cell_style),
            "", "", "", "", "",
        ])

        # 5-3) 부품/공임 목록
        for part in parts:
            part_name = _plain_text(part.get("name", ""))
            part_code = _plain_text(part.get("code", ""))
            part_qty = _plain_text(part.get("quantity", 1))
            try:
                part_unit_price = int(part.get("unit_price", 0))
                part_amount = int(part.get("amount", 0))
            except (ValueError, TypeError):
                part_unit_price = 0
                part_amount = 0
            part_remark = _plain_text(part.get("remark", ""))

            table_data.append([
                Paragraph(part_name, self.cell_style),
                Paragraph(part_code, self.cell_center),
                Paragraph(f"{part_qty} EA", self.cell_center),
                Paragraph(f"{part_unit_price:,}", self.cell_right),
                Paragraph(f"{part_amount:,}", self.cell_right),
                Paragraph(part_remark, self.cell_style),
            ])

        # 빈 행 채우기 (부품·공임을 최소 8행으로 표시)
        min_rows = 8
        data_rows = len(parts)
        for _ in range(max(0, min_rows - data_rows)):
            table_data.append(["", "", "", "", "", ""])

        num_data_rows = len(table_data)

        # 5-4) TOTAL / 최종네고가 / VAT 별도
        table_data.append([
            "", "", "", "",
            Paragraph("<b>TOTAL</b>", self.cell_right),
            Paragraph(f"<b>{total_price:,}</b>", self.cell_right),
        ])
        table_data.append([
            "", "", "", "",
            Paragraph("<b>최종네고가</b>", self.cell_right),
            Paragraph(f"<b>{nego_price:,}</b>", self.cell_right),
        ])
        table_data.append([
            "", "", "", "",
            Paragraph("- VAT 별도 -", self.cell_center),
            "",
        ])

        items_table = Table(table_data, colWidths=col_widths, repeatRows=2, splitInRow=1)

        items_table.setStyle(self._table_style(num_data_rows))
        return items_table

    def _table_style(self, num_data_rows: int) -> TableStyle:
        """품목 수에 맞춰 합계 행의 경계와 병합할 열 위치를 정한다."""
        return TableStyle([
            # 폰트
            ('FONTNAME', (0, 0), (-1, -1), self.font_name),
            ('FONTSIZE', (0, 0), (-1, -1), 9),

            # 정렬
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),

            # 헤더 배경
            ('BACKGROUND', (0, 0), (-1, 0), colors.Color(0.92, 0.92, 0.92)),

            # 데이터 영역 테두리 (TOTAL부터 아래 제외)
            ('INNERGRID', (0, 0), (-1, num_data_rows - 1), 0.5, colors.black),
            ('BOX', (0, 0), (-1, num_data_rows - 1), 1, colors.black),

            # 대표 품목줄 span
            ('SPAN', (0, 1), (-1, 1)),
            ('ALIGN', (0, 1), (0, 1), 'LEFT'),
            ('BACKGROUND', (0, 1), (-1, 1), colors.Color(0.96, 0.96, 0.96)),

            # TOTAL 행
            ('SPAN', (0, num_data_rows), (3, num_data_rows)),
            ('LINEABOVE', (4, num_data_rows), (5, num_data_rows), 1, colors.black),
            ('LINEBELOW', (4, num_data_rows), (5, num_data_rows), 0.5, colors.black),

            # 네고가 행
            ('SPAN', (0, num_data_rows + 1), (3, num_data_rows + 1)),
            ('LINEBELOW', (4, num_data_rows + 1), (5, num_data_rows + 1), 1, colors.black),

            # VAT 행
            ('SPAN', (0, num_data_rows + 2), (3, num_data_rows + 2)),
            ('SPAN', (4, num_data_rows + 2), (5, num_data_rows + 2)),

            # 패딩
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
            ('LEFTPADDING', (0, 0), (-1, -1), 4),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4),
        ])

    def _notes(self, elements: list) -> None:
        """견적서 하단의 기존 단가·수리 관련 특기사항을 유지한다."""
        if self.review:
            return
        elements.append(Spacer(1, 20))
        elements.append(Paragraph(
            "특기사항 :  1. 최종 네고단가는 금회 구매에 한하며, 타사업체에 단가 공개를 금해 줄 것을 요청함.",
            self.note_style,
        ))
        elements.append(Spacer(1, 3))
        elements.append(Paragraph(
            "         2. Overhaul Charge 및 오일교환비 :  - 기본 수리 및 오일교환 : 140,000원",
            self.note_style,
        ))
        elements.append(Paragraph(
            "                                              - 완전 분해 및 오일교환 : 280,000원",
            self.note_style,
        ))


def generate_custom_pdf_estimate(custom_data_list: list[dict]) -> io.BytesIO:
    """미리보기에서 확정한 견적을 건별로 새 페이지에 넣어 한 파일로 반환한다."""
    # 고정 양식을 설정하지 않은 기존 운영 AS는 사용 중인 공급자 정보와 안내를 유지한다.
    if settings.SALES_FORM_DIR or getattr(settings, "DELIVERY_REVIEW", False):
        from .estimate_form import repair_estimate

        return repair_estimate(custom_data_list)
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4, rightMargin=25, leftMargin=25, topMargin=30, bottomMargin=25,
    )
    page = EstimatePage()
    elements = []
    for idx, data in enumerate(custom_data_list):
        if idx:
            elements.append(PageBreak())
        elements.extend(page.build(data))
    doc.build(elements)
    buffer.seek(0)
    return buffer
