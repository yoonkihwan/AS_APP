"""AS 모델 진입점으로 부품·단가·티켓과 공용 개선사항 게시판·즐겨찾기를 등록한다."""

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.functional import cached_property
from simple_history.models import HistoricalRecords

from master_data.models import Brand, Company, CompanyCategory, OutsourceCompany, Tool  # noqa: F401

from .workspace_models import WorkspaceFavorite as WorkspaceFavorite


class Part(models.Model):
    """수리부품/공임 관리"""

    PART_TYPE_CHOICES = [
        ('part', '부품'),
        ('labor', '공임'),
    ]

    brand = models.ForeignKey(
        Brand,
        on_delete=models.PROTECT,
        verbose_name="브랜드",
        related_name="parts",
    )
    part_type = models.CharField(
        "구분",
        max_length=10,
        choices=PART_TYPE_CHOICES,
        default='part',
    )
    tools = models.ManyToManyField(
        Tool,
        verbose_name="적용 장비/툴",
        related_name="parts",
        blank=True,
        help_text="이 부품이 사용되는 장비를 선택하세요. 공용 부품은 여러 장비를 선택할 수 있습니다.",
    )
    name = models.CharField("부품명", max_length=200)
    code = models.CharField("부품코드", max_length=100, blank=True)
    remarks = models.TextField("비고", blank=True)
    history = HistoricalRecords()

    class Meta:
        """부품 입력 목록에서 이름 기준으로 정렬한다."""

        verbose_name = "수리부품"
        verbose_name_plural = "수리부품 관리"
        ordering = ["name"]

    @property
    def default_price(self):
        """기본 단가 (다스 그룹 단가 기준)"""
        default_group = self.group_prices.filter(category__name="다스").first()
        return default_group.price if default_group else 0

    def __str__(self):
        """부품명과 기본 단가를 선택 목록에 표시한다."""
        return f"{self.name} ({self.default_price:,}원)"

    def tool_list(self):
        """적용 장비 목록 표시용"""
        tools = self.tools.all()
        if tools:
            return ", ".join(str(t) for t in tools)
        return "공용 (전체 적용)"

    def get_price_for_company(self, company):
        """업체의 단가 그룹에 맞는 부품 단가를 반환. 미설정 시 None 반환 (fallback 없음)"""
        if company and company.price_group:
            group_price = self.group_prices.filter(category=company.price_group).first()
            if group_price:
                return group_price.price
        return None

class PartPrice(models.Model):
    """수리부품의 단가 그룹별 차등 단가"""

    part = models.ForeignKey(
        Part,
        on_delete=models.CASCADE,
        related_name="group_prices",
        verbose_name="부품",
    )
    category = models.ForeignKey(
        CompanyCategory,
        on_delete=models.CASCADE,
        verbose_name="단가 그룹",
    )
    price = models.PositiveIntegerField("그룹 단가", default=0)

    class Meta:
        """부품과 단가 그룹별 가격을 한 건씩만 등록한다."""

        verbose_name = "단가 그룹별 금액"
        verbose_name_plural = "단가 그룹별 금액"
        unique_together = ["part", "category"]

    def __str__(self):
        """단가 그룹과 금액을 원 단위로 표시한다."""
        return f"[{self.category.name}] {self.price:,}원"


class TicketUsedPart(models.Model):
    """AS 티켓과 사용 부품의 연결 테이블 (단가 스냅샷 보존)"""

    ticket = models.ForeignKey(
        "ASTicket",
        on_delete=models.CASCADE,
        verbose_name="AS 티켓",
        related_name="ticket_used_parts",
    )
    part = models.ForeignKey(
        Part,
        on_delete=models.PROTECT,
        verbose_name="부품",
    )
    quantity = models.PositiveIntegerField("수량", default=1, validators=[MinValueValidator(1)])
    applied_price = models.PositiveIntegerField(
        "적용 단가",
        default=0,
        help_text="수리 완료 시점의 마스터 부품 단가 (스냅샷)",
    )
    created_at = models.DateTimeField("등록일시", auto_now_add=True)

    class Meta:
        """티켓에 추가한 순서대로 적용 단가를 나열한다."""

        constraints = [
            models.CheckConstraint(condition=models.Q(quantity__gt=0), name="as_used_quantity_positive"),
        ]
        verbose_name = "수리 사용 부품 (스냅샷)"
        verbose_name_plural = "수리 사용 부품 (스냅샷)"
        ordering = ["id"]

    def __str__(self):
        """적용 당시의 단가로 티켓과 부품을 식별한다."""
        return f"{self.ticket_id}번 티켓 - {self.part.name} ({self.applied_price:,}원)"


class RepairPreset(models.Model):
    """수리 세트 - 자주 사용하는 부품 조합을 프리셋으로 관리"""

    brand = models.ForeignKey(
        Brand,
        on_delete=models.PROTECT,
        verbose_name="브랜드",
        related_name="repair_presets",
    )
    name = models.CharField("세트명", max_length=200)
    tools = models.ManyToManyField(
        Tool,
        verbose_name="적용 장비/툴",
        related_name="repair_presets",
        blank=True,
        help_text="이 세트가 적용되는 장비를 선택하세요. 비워두면 모든 장비에 표시됩니다.",
    )
    parts = models.ManyToManyField(
        Part,
        verbose_name="포함 부품/공임",
        related_name="presets",
        help_text="이 세트에 포함되는 부품과 공임을 선택하세요.",
    )

    class Meta:
        """저장된 수리 세트를 이름순으로 표시한다."""

        verbose_name = "수리 세트"
        verbose_name_plural = "수리 세트 관리"
        ordering = ["name"]

    def __str__(self):
        """세트명과 포함된 부품의 기본 단가 합계를 보여 준다."""
        return f"{self.name} ({self.total_price:,}원)"

    @property
    def total_price(self):
        """세트에 포함된 부품/공임의 합계 금액"""
        return sum(p.default_price for p in self.parts.all())


# 이력 추적 라이브러리가 HistoricalPart를 이 모듈에 생성하므로 부품을 먼저 등록한다.
# 기존 화면과 데이터 처리 스크립트의 as_app.models 가져오기 경로를 유지한다.
from .tickets import (  # noqa: E402,F401
    ASHistory, ASTicket, EstimateRegistration, EstimateTicket, HoldTicket, InboundBatch,
    InboundTicket, OutboundTicket, OutsourcedTicket, RepairTicket, StatusRegistration, TaxInvoiceTicket,
)


class ASDocument(models.Model):
    """발행한 AS 문서를 티켓에 연결하고 출력 당시 PDF와 취소 근거를 보존한다."""

    class Kind(models.TextChoices):
        """발행 단위와 재발행 규칙을 구분한다."""

        ESTIMATE = "estimate", "수리 견적서"
        STATEMENT = "statement", "거래명세서"

    kind = models.CharField("구분", max_length=12, choices=Kind.choices)
    tickets = models.ManyToManyField(ASTicket, related_name="documents")
    company_name = models.CharField("발행 업체명", max_length=200)
    created_at = models.DateTimeField("발행일시", auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    supply = models.PositiveBigIntegerField("공급가액")
    vat = models.PositiveBigIntegerField("부가세")
    snapshot = models.JSONField("문서 내역")
    pdf = models.BinaryField("보관 PDF")
    voided_at = models.DateTimeField("취소일시", null=True)
    voided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True)
    reason = models.CharField("취소 사유", max_length=200, blank=True)

    @property
    def number(self) -> str:
        """문서 종류와 일련번호를 이용해 저장 파일을 구별한다."""
        prefix = "ASQ" if self.kind == self.Kind.ESTIMATE else "ASD"
        return f"{prefix}-{self.pk:06d}"

    @cached_property
    def current_estimate_pdf(self) -> bytes:
        """발행 시 한 번 생성해 저장과 다운로드에 쓰고 재조회 시에는 당시 내역만 다시 그린다."""
        from .utils.pdf_export import generate_custom_pdf_estimate

        if self.kind != self.Kind.ESTIMATE or self.voided_at:
            raise ValueError("유효한 수리 견적서만 현재 양식으로 출력할 수 있습니다.")
        # 변경된 부품 마스터나 다시 받는 날의 날짜가 원래 견적에 섞이지 않게 한다.
        day = timezone.localdate(self.created_at)
        rows = [{**row, "number": self.number, "quoted_on": day} for row in self.snapshot]
        return generate_custom_pdf_estimate(rows).getvalue()

    @property
    def total(self) -> int:
        """장비별로 확정한 금액을 합산한다."""
        return self.supply + self.vat


class ImprovementRequest(models.Model):
    """포탈 개선사항 요청 게시판"""

    class Status(models.TextChoices):
        """요청 접수부터 처리 결과까지 게시판 진행 상태를 구분한다."""

        PENDING = "PENDING", "접수"
        IN_PROGRESS = "IN_PROGRESS", "검토 중"
        COMPLETED = "COMPLETED", "반영 완료"
        REJECTED = "REJECTED", "반려"

    title = models.CharField("제목", max_length=200)
    content = models.TextField("내용", help_text="개선을 원하는 내용을 자세히 작성해 주세요.")
    author = models.ForeignKey(
        "auth.User",
        on_delete=models.CASCADE,
        verbose_name="작성자",
        related_name="improvement_requests",
    )
    status = models.CharField(
        "처리 상태",
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
    )
    admin_reply = models.TextField(
        "관리자 답변",
        blank=True,
        default="",
        help_text="관리자가 작성하는 답변/처리 결과",
    )
    created_at = models.DateTimeField("작성일", auto_now_add=True)
    updated_at = models.DateTimeField("수정일", auto_now=True)

    class Meta:
        """포털 요청을 최근 작성 순으로 정렬한다."""

        verbose_name = "개선사항 요청"
        verbose_name_plural = "개선사항 요청"
        ordering = ["-created_at"]

    def __str__(self):
        """진행 상태를 요청 제목 앞에 표시한다."""
        return f"[{self.get_status_display()}] {self.title}"
