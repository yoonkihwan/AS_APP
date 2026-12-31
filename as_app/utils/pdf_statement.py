"""AS 출고 명세서를 납품 명세서와 동일한 한글 인쇄 양식으로 만든다."""

from types import SimpleNamespace

from django.utils import timezone

from delivery.documents import _SalesPaper

from ..models import ASDocument, Company


def repair_statement_pdf(doc: ASDocument, company: Company) -> bytes:
    """출고 장비 한 대를 한 행으로 출력하고 실청구액에 부품비를 이중 가산하지 않는다."""
    lines = []
    for entry in doc.snapshot:
        item = SimpleNamespace(
            code=entry["model_name"], spec=f'S/N {entry["serial_number"]}',
            name=f'{"무상 수리" if entry["is_free"] else "수리비"} · {entry["date"]}',
            quantity=1, unit="대", price=entry["supply"], amount=entry["supply"],
        )
        lines.append((item, item))
    parties = SimpleNamespace(
        customer_name=doc.company_name, business_number=company.business_number,
        representative=company.representative, address=company.address,
    )
    recipients = dict.fromkeys(item["manager"] for item in doc.snapshot if item["manager"])
    data = SimpleNamespace(
        department=" · ".join(recipients), subtotal=doc.supply, tax=doc.vat,
        total=doc.total, memo="장비별 수리비의 공급가액 및 부가세를 합산했습니다.",
    )
    paper = _SalesPaper("AS 거래명세서", doc.number, timezone.localdate(doc.created_at))
    return paper.build(data, parties, lines, statement=True)
