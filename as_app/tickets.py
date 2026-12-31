"""AS 입고 묶음과 처리 단계별 티켓, 각 화면이 사용하는 프록시 모델이다."""

from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from master_data.models import Company, OutsourceCompany, Tool


class InboundBatch(models.Model):
    """입고 배치 - 동일 업체/날짜의 여러 품목을 한 번에 입고 등록"""

    inbound_date = models.DateField("입고 날짜")
    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        verbose_name="매출처",
        related_name="inbound_batches",
    )
    manager = models.CharField("담당자/부서", max_length=100, blank=True)
    memo = models.TextField("메모", blank=True, help_text="이번 입고 건에 대한 참고 메모")
    created_at = models.DateTimeField("생성일", auto_now_add=True)

    class Meta:
        """최근 입고 묶음을 먼저 표시한다."""

        verbose_name = "입고 배치"
        verbose_name_plural = "입고 등록"
        ordering = ["-inbound_date", "-created_at"]

    def __str__(self):
        """입고일·업체와 묶음에 포함된 티켓 수를 요약한다."""
        company_name = self.company.name if self.company_id else "미지정"
        count = self.tickets.count() if self.pk else 0
        return f"{self.inbound_date} | {company_name} ({count}건)"

    @property
    def ticket_count(self):
        """저장하기 전에는 연결된 티켓이 없으므로 0을 반환한다."""
        if not self.pk:
            return 0
        return self.tickets.count()


class ASTicket(models.Model):
    """​AS 접수 및 이력 - 입고부터 출고까지 하나의 티켓"""

    class Status(models.TextChoices):
        """AS 상태별 저장 코드와 화면 표시명을 정의한다."""

        INBOUND = "inbound", "입고"
        ESTIMATE_DONE = "estimate_done", "견적완료"
        OUTSOURCED = "outsourced", "수리의뢰"
        REPAIRED = "repaired", "수리완료"
        HOLD = "hold", "수리보류"
        SHIPPED = "shipped", "출고(수리완료)"
        SHIPPED_UNREPAIRED = "shipped_unrepaired", "출고(미수리)"
        DISPOSED = "disposed", "자체폐기"

    # ── 입고 정보 ──
    inbound_batch = models.ForeignKey(
        InboundBatch,
        on_delete=models.SET_NULL,
        verbose_name="입고 배치",
        related_name="tickets",
        null=True,
        blank=True,
    )
    inbound_date = models.DateField("입고 날짜")
    company = models.ForeignKey(
        Company,
        on_delete=models.PROTECT,
        verbose_name="매출처",
        related_name="tickets",
        )
    manager = models.CharField("담당자/부서", max_length=100, blank=True)
    tool = models.ForeignKey(
        Tool,
        on_delete=models.PROTECT,
        verbose_name="장비/툴",
        related_name="tickets",
        )
    serial_number = models.CharField("시리얼 번호", max_length=200)
    symptom = models.TextField("요청사항 및 증상", blank=True)

    # ── 수리 정보 ──
    repair_content = models.TextField("비고", blank=True, help_text="추가 메모 (선택사항)")
    used_parts = models.ManyToManyField(
        "Part",
        through="TicketUsedPart",
        verbose_name="사용 부품/공임",
        related_name="tickets",
        blank=True,
    )
    is_free = models.BooleanField("전액 무상 수리", default=False, help_text="사용 내역을 보존하고 청구액을 0원으로 기록합니다.")
    repair_cost = models.PositiveIntegerField("AS 비용", default=0, help_text="사용 부품/공임 단가 합산 (자동 계산)")
    status = models.CharField(
        "상태",
        max_length=20,
        choices=Status.choices,
        default=Status.INBOUND,
    )
    hold_date = models.DateField("보류 처리일", null=True, blank=True, help_text="수리보류 상태로 변경된 날짜 (자동 기록)")

    # ── 의뢰 정보 ──
    outsource_company = models.ForeignKey(
        OutsourceCompany,
        on_delete=models.SET_NULL,
        verbose_name="의뢰업체",
        related_name="tickets",
        null=True,
        blank=True,
    )
    outsource_date = models.DateField("의뢰 날짜", null=True, blank=True)

    # ── 출고 및 정산 ──
    outbound_date = models.DateField("출고 날짜", null=True, blank=True)
    estimate_status = models.BooleanField("견적서 추출", default=False)
    tax_invoice = models.BooleanField("세금계산서 발행", default=False)

    # ── 관리 필드 ──
    created_at = models.DateTimeField("생성일", auto_now_add=True)
    updated_at = models.DateTimeField("수정일", auto_now=True)

    class Meta:
        """입고일이 같은 경우 최근에 생성한 티켓부터 표시한다."""

        verbose_name = "AS 티켓"
        verbose_name_plural = "AS 티켓"
        ordering = ["-inbound_date", "-created_at"]

    def clean(self):
        """동일 툴+시리얼 번호가 출고 전(활성) 상태로 이미 존재하면 중복 방지"""
        super().clean()
        if self.outbound_date and self.inbound_date and not self.inbound_date <= self.outbound_date <= timezone.localdate():
            raise ValidationError("출고일은 입고일부터 오늘까지여야 합니다.")
        if self.status in (self.Status.SHIPPED, self.Status.SHIPPED_UNREPAIRED) and not self.outbound_date:
            raise ValidationError("출고 상태의 장비는 출고일을 지정해야 합니다.")
        if self.tool_id and self.serial_number:
            active_statuses = [
                self.Status.INBOUND,
                self.Status.ESTIMATE_DONE,
                self.Status.OUTSOURCED,
                self.Status.REPAIRED,
                self.Status.HOLD,
            ]
            qs = ASTicket.objects.filter(
                tool=self.tool,
                serial_number=self.serial_number,
                status__in=active_statuses,
            )
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            if qs.exists():
                raise ValidationError(
                    {"serial_number": "이 장비(%(tool)s)의 시리얼 번호 '%(sn)s'은(는) "
                     "현재 입고/수리 중인 티켓이 있습니다. 출고 완료 후 재입고해 주세요."},
                    params={"tool": self.tool, "sn": self.serial_number},
                )

    def __str__(self):
        """상태·매출처와 장비 시리얼을 함께 표시한다."""
        company_name = self.company.name if self.company_id else "미지정 업체"
        tool_name = str(self.tool) if self.tool_id else "미지정 장비"
        return f"[{self.get_status_display()}] {company_name} - {tool_name} (S/N: {self.serial_number})"


# ──────────────────────────────────────────────
# Proxy Models (Admin 뷰 분리용)
# ──────────────────────────────────────────────


class InboundTicket(ASTicket):
    """입고 등록 전용 프록시 모델"""

    class Meta:
        """기존 AS 티켓을 입고 화면에 연결한다."""

        proxy = True
        verbose_name = "입고 등록"
        verbose_name_plural = "입고 등록"


class RepairTicket(ASTicket):
    """수리 기록 전용 프록시 모델"""

    class Meta:
        """기존 AS 티켓을 구 수리 기록 화면에 연결한다."""

        proxy = True
        verbose_name = "수리 기록 등록"
        verbose_name_plural = "수리 기록 등록"


class OutboundTicket(ASTicket):
    """출고 처리 전용 프록시 모델"""

    class Meta:
        """기존 AS 티켓을 구 출고 화면에 연결한다."""

        proxy = True
        verbose_name = "출고 등록"
        verbose_name_plural = "출고 등록"


class ASHistory(ASTicket):
    """AS 통합 이력 조회 전용 프록시 모델"""

    class Meta:
        """기존 AS 티켓을 통합 이력 화면에 연결한다."""

        proxy = True
        verbose_name = "AS 이력"
        verbose_name_plural = "통합 이력"


class EstimateTicket(ASTicket):
    """견적서 발행 전용 프록시 모델 (데모)"""

    class Meta:
        """기존 AS 티켓을 견적서 발행 화면에 연결한다."""

        proxy = True
        verbose_name = "견적서 발행 (데모)"
        verbose_name_plural = "견적서 발행 (데모)"


class TaxInvoiceTicket(ASTicket):
    """세금계산서 발행 처리 전용 프록시 모델"""

    class Meta:
        """기존 AS 티켓을 세금계산서 확인 화면에 연결한다."""

        proxy = True
        verbose_name = "세금계산서 등록"
        verbose_name_plural = "세금계산서 등록"


class OutsourcedTicket(ASTicket):
    """수리의뢰 현황 전용 프록시 모델"""

    class Meta:
        """기존 AS 티켓을 구 의뢰 화면에 연결한다."""

        proxy = True
        verbose_name = "수리의뢰 현황"
        verbose_name_plural = "수리의뢰 현황"


class HoldTicket(ASTicket):
    """수리보류 등록 전용 프록시 모델"""

    class Meta:
        """기존 AS 티켓을 구 보류 화면에 연결한다."""

        proxy = True
        verbose_name = "수리보류 등록"
        verbose_name_plural = "수리보류 등록"


class EstimateRegistration(ASTicket):
    """견적등록 전용 프록시 모델 (기존 수리기록등록 + 수리보류등록을 대체)"""

    class Meta:
        """기존 AS 티켓을 견적 등록 화면에 연결한다."""

        proxy = True
        verbose_name = "견적등록"
        verbose_name_plural = "견적등록"


class StatusRegistration(ASTicket):
    """상태 등록 전용 프록시 모델 (출고/의뢰/보류 일괄처리를 통합)"""

    class Meta:
        """기존 AS 티켓을 상태 등록 화면에 연결한다."""

        proxy = True
        verbose_name = "상태 등록"
        verbose_name_plural = "상태 등록"
