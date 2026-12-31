"""견적·발주·명세 발행 트랜잭션에서 PDF 또는 엑셀 원본 하나를 보관한다."""

from . import documents
from .models import DocumentArchive, PurchaseOrder, Quote, Statement

Paper = Quote | PurchaseOrder | Statement


def archive_document(document: Paper, *, at_issue: bool = True) -> DocumentArchive:
    """이미 저장한 원본은 교체하지 않는다. 구형 문서를 복원해 보관한 경우를 구별한다."""
    if isinstance(document, Quote):
        if not document.issued_on:
            raise ValueError("발행하지 않은 견적서는 보관할 수 없습니다.")
        field, render = "quote", documents.quote_pdf
    elif isinstance(document, PurchaseOrder):
        field, render = "order", documents.order_excel
    elif isinstance(document, Statement):
        field, render = "statement", documents.statement_pdf
    else:
        raise TypeError("지원하지 않는 문서입니다.")

    # 한 건에 대한 동시 요청도 동일한 보관본을 받도록 문서별 일대일 제약을 이용한다.
    archive, _ = DocumentArchive.objects.get_or_create(
        **{field: document}, defaults={"at_issue": at_issue, "content": lambda: render(document)},
    )
    return archive


def archived_bytes(document: Paper) -> bytes:
    """보관 기능 도입 전 거래는 첫 재출력에서 보관하고, 그 뒤에는 보관 파일을 사용한다."""
    try:
        archive = document.document_archive
    except DocumentArchive.DoesNotExist:
        archive = archive_document(document, at_issue=False)
    return bytes(archive.content)
