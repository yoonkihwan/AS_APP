"""납품과 수리 견적을 매출 견적서 원본의 각 6열·24행 및 23행 인쇄 위치에 배치한다."""

from io import BytesIO
from typing import NamedTuple

from django.utils import timezone

from .sales_form import Row, Sheet, paginate, wrapped


class Layout(NamedTuple):
    """고정 영역과 같은 원본에서 측정한 경계 좌표와 글자 크기다."""

    prefix: str
    edges: tuple
    head: float
    top: float
    step: float
    count: int
    bottom: float
    size: float


SALES = Layout("quote", (36.2, 181.8, 278.8, 314.0, 383.6, 468.6, 559.6), 244, 260.9, 18.6, 24, 799.3, 9.2)
REPAIR = Layout("repair", (13.2, 171.7, 277.5, 315.7, 391.3, 483.5, 582.1), 268.3, 287.2, 18, 23, 791.3, 10.6)


def _repair_fields(paper: Sheet, data: dict) -> None:
    """수리 원본의 수신처와 날짜·기한을 각 칸에 배치해 글꼴에 따른 공백 폭 차이를 없앤다."""
    paper.text(data["customer"], 15.2, 170, 120.6, 14, bold=True)
    paper.text("귀중", 191.6, 220, 120.6, 14, bold=True)
    paper.rule(13.2, 124.4, 240.1, 124.4, 0.96)
    for i, label in enumerate(("참조", "금액", "납품기일", "지불조건", "유효기간", "견적일자", "제목")):
        y = 138.5 if not i else 158.1 + (i-1)*19.2
        if len(label) == 2:
            paper.text(label[0], 15.2, 27.2, y, 12)
            paper.text(label[1], 51.2, 63.2, y, 12)
        else:
            paper.text(label, 15.2, 63.2, y, 12, "left")
        paper.text(":", 69.2, 75.2, y, 12)
        paper.rule(13.2, y+4.5, 240.1, y+4.5, 0.96)
    paper.text("발주후", 93.2, 129.2, 177.3, 12, "left")
    for y, days in ((177.3, "90"), (215.7, "30")):
        paper.text(days, 165.2, 177.2, y, 12)
        paper.text("일", 204.6, 216.6, y, 12)
    day = data["day"]
    for left, width, value in ((81.2, 24, day.strftime("%Y")), (111.2, 12, "년"),
                               (141.2, 12, day.strftime("%m")), (159.2, 12, "월"),
                               (189.2, 12, day.strftime("%d")), (204.6, 12, "일")):
        paper.text(value, left, left+width, 234.9, 12)
    paper.text(data["title"], 81.2, 239, 254.1, 12, "left")


def _heading(paper: Sheet, data: dict, layout: Layout) -> None:
    """수신처와 참조·조건을 왼쪽에, 공급자와 직인·로고를 오른쪽에 둔다."""
    edges, top, head = layout.edges, layout.top, layout.head
    if not paper.fixed(layout.prefix + "-title"):
        paper.text("견     적     서", 208, 389, 75.5, 25, bold=True)
        paper.rule(208, 78.5, 389, 78.5)
    if not paper.fixed(layout.prefix + "-seller"):
        paper.text("예 시 상 사", 320, 540, 124, 21)
        paper.text("가상시 예시로 20", 320, 540, 146, 11)
    if layout == REPAIR:
        _repair_fields(paper, data)
    else:
        _sales_fields(paper, data)
    if paper.fixed(layout.prefix + "-columns"):
        return
    paper.pdf.setFillGray(0.91)
    paper.pdf.rect(edges[0], 841.92-top, edges[-1]-edges[0], top-head, fill=1, stroke=0)
    paper.pdf.setFillGray(0)
    paper.box(edges[0], head, edges[-1], top)
    for i, value in enumerate(("Description", "Model", "Qty", "Unit price", "Amount", "Remark")):
        if i:
            paper.rule(edges[i], head, edges[i], top)
        paper.text(value, edges[i]+2, edges[i+1]-2, top-4.5, 9.5, bold=True)


def _sales_fields(paper: Sheet, data: dict) -> None:
    """납품용 양식의 조건과 날짜는 해당 견적의 입력 문구를 유지한다."""
    left, right, first, spacing = 36, 244, 129, 17.04
    paper.text(data["customer"], left+2, right-52, first-16, 13, bold=True)
    paper.text("귀중", right-52, right-9, first-16, 13, bold=True)
    fields = (
        ("참      조", data["department"]), ("금      액", ""),
        ("납품기일", data["due"]), ("지불조건", data["terms"]),
        ("유효기간", data["validity"]), ("견적일자", data["day"].strftime("%Y 년     %m 월     %d 일")),
        ("제      목", data["title"]),
    )
    paper.rule(left, first-spacing+4, right, first-spacing+4, 0.75)
    for i, (label, value) in enumerate(fields):
        y = first + i*spacing
        paper.text(label, left+2, left+47, y, 10.7, "left")
        paper.text(":", left+48, left+58, y, 10.7)
        if i == 4 and value.replace(" ", "").removeprefix("견적일로부터") == "30일":
            paper.text("30", 168, 194, y, 10.5)
            paper.text("일", 210, 224, y, 10.5)
        else:
            paper.text(value, left+62, right-1, y, 9.3 if i == 6 else 10.5, "left")
        paper.rule(left, y+4, right, y+4, 0.7)


def _grid(paper: Sheet, rows: list, notes: list[str], layout: Layout) -> None:
    """일반 행과 장비명, 합계, 최종네고가, 부가세 안내의 병합 범위를 구분한다."""
    edges, step, size = layout.edges, layout.step, layout.size
    bottom = layout.top + step*layout.count
    paper.box(edges[0], layout.top, edges[-1], layout.bottom)
    for n in range(layout.count):
        y = layout.top + n*step
        kind, value = rows[n] if n < len(rows) else ("empty", "")
        for idx, edge in enumerate(edges[1:-1], 1):
            if (kind == "net" and idx == 4) or (kind == "repair" and idx == 1):
                continue
            paper.rule(edge, y, edge, y+step, 0.46)
        paper.rule(edges[0], y+step, edges[-1], y+step, 0.46)
        if kind == "item":
            paper.detail(value, edges, y+13.1, size)
        elif kind == "repair":
            paper.text(value, edges[0]+2, edges[2]-3, y+13.1, 10.1, "left", True)
        elif kind == "net":
            paper.text("최종네고가", edges[3], edges[5], y+13.1, 10.1, bold=True)
        elif kind == "repair_net":
            paper.text("최종네고가", edges[3]+2, edges[4]-2, y+13.1, size, bold=True)
            paper.text(f"{value:,}", edges[4]+2, edges[5]-6, y+13.1, size, "right", True)
        elif kind == "total":
            paper.text("TOTAL", edges[3], edges[4], y+13.1, size)
            paper.text(f"{value:,}", edges[4]+2, edges[5]-6, y+13.1, size, "right")
        elif kind == "vat":
            paper.text("- VAT 별도 -", edges[4], edges[5], y+13.1, size)
    paper.text("특기사항 :", edges[0]+2, edges[0]+55, bottom+12, 9.2, "left")
    for i, note in enumerate(notes):
        paper.text(note, 93, 556, bottom+12+i*11, 9.1, "left")


def _items(paper: Sheet, rows: list[Row], layout=SALES) -> list:
    """긴 품명·규격은 여러 줄에 걸쳐 인쇄하되 금액은 품목별로 한 번씩만 표시한다."""
    return [[("item", line) for line in paper.cell_rows(row, layout.edges, layout.size)] for row in rows]


def _render(paper: Sheet, data: dict, blocks: list, tail: list, reference="", layout=SALES) -> None:
    """한 견적의 모든 쪽에 동일한 조건을 표시하고 마지막 쪽에서 전체 금액을 확인한다."""
    pages = paginate(blocks, layout.count, tail)
    notes = wrapped(data["memo"], paper.font, 460, 9.1)
    # 특기사항은 8줄씩 표시하고 길면 같은 양식의 다음 장으로 이어 쓴다.
    while len(notes) > len(pages)*8:
        pages.append([])
    for i, rows in enumerate(pages):
        _heading(paper, data, layout)
        _grid(paper, rows, notes[i*8:(i+1)*8], layout)
        paper.finish_page(i+1, len(pages), reference=reference)


def sales_estimate(quote, *, preview: bool) -> bytes:
    """근거가 있는 원단가만 네고 전 표에 넣고 판매단가로 계산한 최종 금액만 청구한다."""
    paper = Sheet("견적서", quote.number, preview=preview)
    data = dict(customer=quote.customer_name, department=quote.department, day=quote.quoted_on,
                due=quote.due_on.strftime("%Y 년     %m 월     %d 일") if quote.due_on else quote.lead_time,
                title=quote.title, terms=quote.terms, validity=quote.validity, memo=quote.memo)
    lines = list(quote.lines.all())

    def line(row, price: int) -> Row:
        """사내 품목 식별자는 모델·규격이 비어 있고 일반 품번일 때만 보조로 쓴다."""
        model = row.spec or ("" if row.code.startswith("REF-") else row.code)
        return Row(row.name, model, f"{row.quantity:,} {row.unit}", f"{price:,}", f"{row.quantity*price:,}")

    blocks = []
    # 일부 품목의 원단가가 불명확하면 원단가 합계나 일괄 할인율을 역산하지 않는다.
    paired = lines and all(r.original_price is not None for r in lines)
    if paired:
        blocks = _items(paper, [line(r, r.original_price) for r in lines])
        blocks.append([("total", sum(r.quantity*r.original_price for r in lines))])
    items = _items(paper, [line(r, r.price) for r in lines])
    if items:
        items[0].insert(0, ("net", ""))
    tail = [("total", quote.subtotal), ("vat", "")]
    if paired and len(blocks) + len(items) + len(tail) > SALES.count:
        # 전후 두 표가 다른 쪽에 인쇄돼도 각각 어떤 가격인지 구분한다.
        blocks[0].insert(0, ("repair", "네고 전 단가"))
    _render(paper, data, blocks + items, tail, f"부가세 포함 합계 {quote.total:,}원")
    return paper.finish()


def repair_estimate(records: list[dict]) -> BytesIO:
    """수리 장비별 일련번호·부품·공임·네고가를 원래 장비별 발행 단위로 인쇄한다."""
    paper = Sheet("수리 견적서", records[0].get("number", ""))
    # 수리 원본이 별도 설정된 경우 더 넓은 수리 표와 해당 직인 영역을 함께 사용한다.
    layout = REPAIR if paper.folder and (paper.folder / "repair-title.png").exists() else SALES
    for record in records:
        model = record.get("model_name", "")
        serial = record.get("serial_number", "")
        heading = f"{model} 수리비" + (f"(Ser.No.{serial})" if serial else "")
        data = dict(customer=record["company_name"], department="", day=record.get("quoted_on") or timezone.localdate(),
                    due="발주후         90        일", terms="", validity="30일",
                    title=record.get("title") or f"{model} 수리비 견적", memo="전액 무상 수리 · 청구액 0원" if record.get("is_free") else "")
        parts = [Row(part["name"], part.get("code", ""), f"{part['quantity']} EA",
                     f"{part['unit_price']:,}", f"{part['amount']:,}", part.get("remark", ""))
                 for part in record["parts"]]
        blocks = [[("repair", heading)]] + _items(paper, parts, layout)
        tail = [("total", record["total_price"]), ("empty", ""), ("repair_net", record["nego_price"]), ("vat", "")]
        _render(paper, data, blocks, tail, layout=layout)
    return BytesIO(paper.finish())
