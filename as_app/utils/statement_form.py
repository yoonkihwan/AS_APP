"""납품 회차와 AS 출고에 공용으로 쓰는 20행 거래명세서 양식."""

from .sales_form import Row, Sheet, paginate, wrapped

EDGES = (16.7, 39.8, 166.5, 281.8, 327.9, 408.5, 505.0, 574.9)
STEP, TOP, COUNT = 18, 241.1, 20


def _company(paper: Sheet, values, seller=False) -> None:
    """좌측 공급받는 자와 우측 공급자 칸을 원본과 같은 위치에 나누어 그린다."""
    if seller and paper.fixed("sheet-seller"):
        return
    name, number, owner, address = values
    x, side, label, company, chief, end = (
        (293, 316.3, 373.9, 466.1, 505, 574.9) if seller else (16.7, 39.8, 97.4, 189.6, 224.1, 281.7)
    )
    paper.box(x, 107, end, 199.7)
    for edge in (side, label):
        paper.rule(edge, 107, edge, 199.7)
    for edge in (company, chief):
        paper.rule(edge, 138, edge, 169)
    for y in (138, 169):
        paper.rule(side, y, end, y)
    vertical = "공급자" if seller else "공급받는자"
    for i, char in enumerate(vertical):
        paper.text(char, x, side, 157.5+(i-len(vertical)//2)*13.5, 10.8)
    for text, y in (("등록번호", 126.8), ("상   호", 150.7), ("(법인명)", 164.3), ("사업장", 181.5), ("주   소", 195)):
        paper.text(text, side+2, label-2, y, 10.7)
    paper.text("대표", company, chief, 157.6, 10.5)
    paper.text(number, label+2, end-2, 128, 13.7)
    paper.text(name, label+2, company-2, 157.6, 10)
    paper.text(owner, chief+2, end-2, 157.6, 9)
    addr = " ".join(address.split())
    lines = wrapped(addr, paper.font, end-label-5, 9.4)
    if len(lines) > 1:
        paper.text(lines[0], label+2, end-2, 181.6, 9.4)
        paper.text("".join(lines[1:]), label+2, end-2, 194, 9.4)
    else:
        paper.text(addr, label+2, end-2, 188, 9.8)


def _header(paper: Sheet, company, day) -> None:
    """작성일과 문서번호, 공급받는 자·공급자, 한영 열 이름을 출력한다."""
    if not paper.fixed("sheet-title"):
        paper.text("거  래  명  세  서", 195, 380, 73.1, 20, bold=True)
    paper.text(day.strftime("작성일자  :  %Y년  %m월  %d일"), 18, 188, 97, 11.7, "left")
    paper.text(f"일련번호  :  {paper.number}", 376, 536, 97, 11.5, "left")
    paper.rule(16.7, 101, 189.6, 101, 0.8)
    paper.rule(374, 101, 536, 101, 0.8)
    _company(paper, (company.customer_name, company.business_number, company.representative, company.address))
    _company(paper, ("예시상사", "000-00-00001", "가상대표", "가상시 예시로 20"), True)
    if not paper.fixed("sheet-columns"):
        paper.box(EDGES[0], 207.8, EDGES[-1], TOP)
        labels = (("", "No."), ("품    명", "DESCRIPTION"), ("규    격", "SPECIFICATION"),
                  ("수량", "Q'TY"), ("단  가", "UNITPRICE"), ("금  액", "AMOUNT"), ("", "비   고"))
        for i, (label, english) in enumerate(labels):
            left, end = EDGES[i:i+2]
            if i:
                paper.rule(left, 208, left, TOP)
            paper.text(label, left, end, 222, 11)
            paper.text(english, left+2, end-2, 236 if label else 229, 10.5)


def _grid(paper: Sheet, rows: list, start: int) -> None:
    """20행을 유지하고 품명이나 규격이 긴 품목의 다음 줄에는 순번을 중복하지 않는다."""
    bottom = TOP + STEP*COUNT
    paper.box(EDGES[0], TOP, EDGES[-1], bottom)
    for edge in EDGES[1:-1]:
        paper.rule(edge, TOP, edge, bottom)
    for n in range(COUNT):
        y = TOP + STEP*n
        if n:
            paper.rule(EDGES[0], y, EDGES[-1], y)
        number, value = rows[n] if n < len(rows) else ("", None)
        paper.text(number or (start+n+1 if not isinstance(value, Row) else ""), 17, 39, y+13, 10.6)
        if isinstance(value, Row):
            paper.detail(value, EDGES[1:], y+13, 10.5)
        elif value == "vat":
            paper.text("- VAT 별도 -", EDGES[5], EDGES[6], y+13, 10)
        elif value is not None:
            paper.text("TOTAL", EDGES[4], EDGES[5], y+13, 10.5, bold=True)
            paper.text(f"{value:,}", EDGES[5]+2, EDGES[6]-6, y+13, 10.7, "right", True)


def _footer(paper: Sheet, document, notes: list, final: bool) -> None:
    """각 장에 검수·인수 칸을 그리고 문서 합계와 세액은 마지막 장에만 인쇄한다."""
    paper.text("※  특기사항", 19, 114, 613, 10.8, "left")
    for i, note in enumerate(notes):
        paper.text(note, 20, 300, 625+i*10, 9.1, "left")
    paper.box(304.7, 601.1, 574.9, 655.1)
    paper.rule(408.5, 601, 408.5, 655)
    paper.rule(505, 601, 505, 655)
    amounts = (("공 급 가 액", document.subtotal), ("부 가 세 액", document.tax), ("합 계 금 액", document.total))
    for i, (label, value) in enumerate(amounts):
        if i:
            paper.rule(305, 601.1+i*18, 575, 601.1+i*18)
        paper.text(label, 305, 408.5, 614+i*18, 10.7)
        if final:
            paper.text(f"{value:,}", 411, 499, 614.5+i*18, 11.3, "right", i == 2)
    paper.box(16.7, 667, 143.3, 742)
    paper.rule(39.8, 667, 39.8, 742)
    for i, letter in enumerate("정문확인"):
        paper.text(letter, 17, 39, 687+i*14.6, 11.5, bold=True)
    paper.text("상기 물품을 정히 인수함", 201, 431, 683.8, 11)
    paper.box(201, 693, 431, 742)
    paper.rule(258.5, 693, 258.5, 742)
    paper.rule(201, 717.5, 431, 717.5)
    paper.text("부서명", 201, 258.5, 709.2, 11.5, bold=True)
    paper.text(document.department, 262, 428, 709.2, 10.7)
    paper.text("인수자", 201, 258.5, 734, 11.5, bold=True)
    if not paper.fixed("sheet-sign"):
        paper.text("예 시 상 사", 225, 369, 775, 16, bold=True)


def statement_form(number, day, document, company, lines, *, preview=False) -> bytes:
    """출고 수량과 문서별 비고만 전달받는다. 타 거래의 정보나 매입 단가를 참조하지 않는다."""
    paper = Sheet("거래명세서", number, preview=preview)
    blocks = []
    for i, (entry, source) in enumerate(lines, 1):
        model = source.spec or ("" if source.code.startswith("REF-") else source.code)
        row = Row(source.name, model, f"{entry.quantity:,} {source.unit}", f"{source.price:,}", f"{entry.amount:,}")
        cells = paper.cell_rows(row, EDGES[1:], 10.5)
        blocks.append([(i if not j else "", cell) for j, cell in enumerate(cells)])
    pages = paginate(blocks, COUNT, [("", document.subtotal), ("", "vat")])
    notes = wrapped(document.memo, paper.font, 278, 9.1)
    while len(notes) > len(pages)*4:
        pages.append([])
    for i, rows in enumerate(pages):
        _header(paper, company, day)
        _grid(paper, rows, i*COUNT)
        _footer(paper, document, notes[i*4:(i+1)*4], i == len(pages)-1)
        paper.finish_page(i+1, len(pages))
    return paper.finish()
