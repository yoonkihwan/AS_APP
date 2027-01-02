"""완료 한 건과 유효한 고객용 문서를 연결한다. 문서 수에 따라 거래 금액을 반복하지 않는다."""

from dataclasses import dataclass
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from django.core.exceptions import ValidationError
from django.db.models import Prefetch
from django.urls import reverse

from as_app.models import ASDocument, ASTicket

from .completed import CompletedRow
from .models import Quote, Statement
from .revision_archive import archived_bytes


@dataclass(frozen=True)
class PDF:
    """목록에는 링크만 쓰고 파일 본문은 내려받을 때 읽는다."""

    source: str
    pk: int
    number: str
    restored: bool = False
    grouped: int = 1
    outside_period: bool = False

    @property
    def url(self) -> str:
        """기존 문서별 권한 검사와 재출력 처리를 그대로 사용한다."""
        routes = {"quote": "delivery:quote_pdf", "statement": "delivery:statement_pdf", "as": "admin:as_app_as_pdf"}
        return reverse(routes[self.source], args=[self.pk])

    @property
    def filename(self) -> str:
        """고정된 메뉴명과 문서번호만 파일명으로 써서 내부 정보와 입력 문자를 제외한다."""
        category = "AS" if self.source == "as" else "납품"
        label = "견적서" if self.number.startswith(("Q-", "ASQ-")) else "거래명세서"
        prefix = "복원본_" if self.restored else ""
        return f"{category}/{prefix}{label}_{self.number}.pdf"


@dataclass
class RowPapers:
    """서로 다른 AS 발행 묶음과 기존 발행 체크만 있는 경우를 구분한다."""

    quote: PDF | None = None
    statement: PDF | None = None
    legacy_estimate: bool = False
    unrepaired: bool = False

    @property
    def issued(self) -> list[PDF]:
        """현재 유효한 문서번호로 검색하고 파일을 모은다."""
        return [item for item in (self.quote, self.statement) if item]


def _sales_pdf(source: str, document: Quote | Statement) -> PDF:
    """보관 기능 도입 전 거래를 발행 원본처럼 표시하지 않는다."""
    archive = getattr(document, "document_archive", None)
    return PDF(source, document.pk, document.number, restored=not archive or not archive.at_issue)


def _sale_links(ids: dict[int, int], links: dict) -> None:
    """실제 납품한 회차와 원견적만 가져온다. 매입 발주서는 조회하지 않는다."""
    statements = Statement.objects.filter(
        pk__in=ids, cancelled_at=None, quote__cancelled_at=None, quote__is_draft=False,
    ).select_related("quote", "document_archive", "quote__document_archive").defer(
        "document_archive__content", "quote__document_archive__content",
    )
    for sheet in statements:
        if ids[sheet.pk] != sheet.quote.customer_id:
            continue
        papers = links["delivery", sheet.pk]
        papers.statement = _sales_pdf("statement", sheet)
        if sheet.quote.issued_on:
            papers.quote = _sales_pdf("quote", sheet.quote)


def _as_links(ids: dict[int, int], links: dict) -> None:
    """한 파일에 여러 대가 묶였으면 다른 달 또는 미출고 장비의 포함 여부도 확인한다."""
    for pk, issued, status in ASTicket.objects.filter(pk__in=ids).values_list("pk", "estimate_status", "status"):
        papers = links["as", pk]
        papers.legacy_estimate = issued
        papers.unrepaired = status == ASTicket.Status.SHIPPED_UNREPAIRED

    docs = ASDocument.objects.filter(tickets__in=ids, voided_at=None).exclude(pdf=b"").distinct().only("kind")
    for doc in docs.prefetch_related(Prefetch("tickets", queryset=ASTicket.objects.only("pk", "company_id"))):
        tickets = {t.pk: t.company_id for t in doc.tickets.all()}
        # 같은 이름의 다른 매출처가 낀 문서는 링크와 ZIP 양쪽에서 제외한다.
        if len(set(tickets.values())) != 1:
            continue
        file = PDF("as", doc.pk, doc.number, grouped=len(tickets), outside_period=bool(tickets.keys() - ids.keys()))
        for pk, company in tickets.items():
            if ids.get(pk) != company:
                continue
            if doc.kind == ASDocument.Kind.ESTIMATE:
                links["as", pk].quote = file
            elif doc.kind == ASDocument.Kind.STATEMENT:
                links["as", pk].statement = file


def documents_for(rows: list[CompletedRow]) -> dict[tuple[str, int], RowPapers]:
    """필터링 전 전체 완료 내역에서 문서를 찾되 서명에 쓰는 원거래 객체에는 손대지 않는다."""
    links = {(row.kind, row.pk): RowPapers() for row in rows}
    _sale_links({r.pk: r.customer_id for r in rows if r.kind == "delivery"}, links)
    _as_links({r.pk: r.customer_id for r in rows if r.kind == "as"}, links)
    return links


def month_files(links: dict[tuple[str, int], RowPapers]) -> dict[tuple[str, int], PDF]:
    """분할 납품의 공통 견적이나 장비 여러 대의 묶음 문서는 ZIP에 한 번만 넣는다."""
    return {(doc.source, doc.pk): doc for pair in links.values() for doc in pair.issued if not doc.outside_period}


def month_zip(rows: list[CompletedRow]) -> bytes:
    """한 업체·한 완료월의 보관 PDF를 읽는다. 매입·취소 문서와 범위 밖 AS 묶음은 제외한다."""
    if len({(r.customer_id, r.day.year, r.day.month) for r in rows}) != 1:
        raise ValidationError("매출처 한 곳과 한 달을 선택하세요.")
    files = month_files(documents_for(rows))
    if not files:
        raise ValidationError("이 달에 함께 내려받을 수 있는 견적서와 거래명세서가 없습니다.")

    # 파일 본문은 필요한 문서만 작은 묶음으로 읽고 중간에 취소된 파일이 있으면 다시 조회한다.
    company_id = rows[0].customer_id
    sources = {
        "quote": Quote.objects.filter(
            customer_id=company_id, issued_on__isnull=False, is_draft=False, cancelled_at=None,
        ).select_related("document_archive"),
        "statement": Statement.objects.filter(
            quote__customer_id=company_id, quote__cancelled_at=None, quote__is_draft=False, cancelled_at=None,
        ).select_related("quote", "document_archive"),
        "as": ASDocument.objects.filter(voided_at=None).only("pdf"),
    }
    stream = BytesIO()
    with ZipFile(stream, "w", ZIP_DEFLATED) as archive:
        for source, documents in sources.items():
            ids = [pk for kind, pk in files if kind == source]
            for record in documents.filter(pk__in=ids).order_by("pk").iterator(chunk_size=10):
                item = files.pop((source, record.pk))
                data = bytes(record.pdf) if source == "as" else archived_bytes(record)
                archive.writestr(item.filename, data)
    if files:
        raise ValidationError("보관 내역이 바뀌었습니다. 완료 대장을 새로 조회하세요.")
    return stream.getvalue()
