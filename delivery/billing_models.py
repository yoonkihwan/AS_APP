"""외부 세금계산서 한 장에 포함한 실제 납품·AS 출고 내역과 확인 이력을 보관한다."""

from django.conf import settings
from django.db import models
from django.db.models import Q


class InvoiceBatch(models.Model):
    """같은 매출처의 세금계산서 발행 확인 한 건이다. 직접 발급이나 전송은 하지 않는다."""

    customer = models.ForeignKey("master_data.Company", on_delete=models.PROTECT, related_name="invoice_batches")
    customer_name = models.CharField("발행 당시 상호", max_length=200)
    business_number = models.CharField("사업자등록번호", max_length=20, blank=True)
    issued_on = models.DateField("외부 발행일")
    reference = models.CharField("외부 승인번호", max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                     related_name="+", null=True, blank=True)
    cancel_reason = models.CharField(max_length=250, blank=True)

    class Meta:
        """승인번호를 기록했다면 같은 업체에 동일 번호를 중복 반영할 수 없다."""

        ordering = ["-issued_on", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["customer", "reference"], name="billing_reference_active",
                                    condition=Q(cancelled_at=None) & ~Q(reference="")),
        ]

    @property
    def number(self) -> str:
        """외부 승인번호와 구분하는 내부 기록번호다."""
        return f"B-{self.issued_on:%y%m%d}-{self.pk:04d}"


class InvoiceEntry(models.Model):
    """기록 당시 금액과 대상의 식별 정보를 보존한다. 취소 시 행 자체를 삭제하지 않는다."""

    batch = models.ForeignKey(InvoiceBatch, on_delete=models.PROTECT, related_name="entries")
    statement = models.ForeignKey("delivery.Statement", on_delete=models.PROTECT, null=True,
                                  related_name="billing_entries")
    ticket = models.ForeignKey("as_app.ASTicket", on_delete=models.PROTECT, null=True,
                               related_name="billing_entries")
    active = models.BooleanField(default=True)
    day = models.DateField("완료일")
    number = models.CharField("원문서 번호", max_length=64)
    description = models.TextField("고객용 내역")
    manager = models.CharField("담당", max_length=100, blank=True)
    supply = models.PositiveBigIntegerField("공급가액")
    vat = models.PositiveBigIntegerField("부가세")

    class Meta:
        """같은 원거래가 동시에 두 청구에 연결되지 않도록 DB에서도 제한한다."""

        constraints = [
            models.CheckConstraint(
                condition=(Q(statement=None, ticket__isnull=False) | Q(statement__isnull=False, ticket=None)),
                name="billing_entry_one_source",
            ),
            models.UniqueConstraint(fields=["statement"], condition=Q(active=True), name="billing_one_statement"),
            models.UniqueConstraint(fields=["ticket"], condition=Q(active=True), name="billing_one_ticket"),
        ]

    @property
    def total(self) -> int:
        """각 원문서에서 확정한 세액을 사용한다."""
        return self.supply + self.vat

    @property
    def kind(self) -> str:
        """대장과 발행 이력에 같은 구분값을 사용한다."""
        return "delivery" if self.statement_id else "as"
