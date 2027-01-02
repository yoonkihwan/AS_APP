"""공용 품목, 매입처의 발주 정보, 매출처·매입처별 단가 이력을 보관한다."""

from django.conf import settings
from django.db import models
from django.utils import timezone


class Item(models.Model):
    """견적과 발주에 함께 쓰는 납품 품목이다. 규격이나 단위가 다르면 코드를 구분한다."""

    name = models.CharField("품목명", max_length=200)
    code = models.CharField("품목코드", max_length=100, unique=True)
    spec = models.CharField("모델·규격", max_length=200, blank=True)
    unit = models.CharField("단위", max_length=20, default="EA")

    class Meta:
        """품목명과 코드 순으로 정렬한다."""

        verbose_name = verbose_name_plural = "납품 품목"
        ordering = ("name", "code")

    def __str__(self) -> str:
        """품목명이 같아도 코드를 보고 구별할 수 있게 한다."""
        return f"{self.name} ({self.code})"


class Supplier(models.Model):
    """기존 의뢰업체·입고업체의 연락처와 메모를 유지하면서 발주 정보만 추가한다."""

    company = models.OneToOneField(
        "master_data.OutsourceCompany", on_delete=models.PROTECT,
        verbose_name="의뢰업체·입고업체", related_name="delivery_supplier",
    )
    order_name = models.CharField("발주서용 업체명", max_length=200, blank=True)
    contact = models.CharField("발주 담당자", max_length=100, blank=True)
    phone = models.CharField("발주 연락처", max_length=100, blank=True)
    email = models.EmailField("수신 이메일", blank=True)
    terms = models.CharField("지불조건", max_length=200, blank=True)
    show_price = models.BooleanField("발주서에 매입단가와 금액 표시", default=False)

    class Meta:
        """업체명 순서로 발주 대상을 표시한다."""

        verbose_name = verbose_name_plural = "매입처"
        ordering = ("company__name",)

    def __str__(self) -> str:
        """평소에는 기존 업체명을 사용한다."""
        return self.company.name


class Price(models.Model):
    """적용일마다 단가나 중지 기록을 추가한다. 같은 날의 정정은 마지막 등록을 적용한다."""

    item = models.ForeignKey(Item, on_delete=models.PROTECT, verbose_name="품목")
    customer = models.ForeignKey(
        "master_data.Company", on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="매출처", related_name="delivery_prices",
    )
    supplier = models.ForeignKey(
        Supplier, on_delete=models.PROTECT, null=True, blank=True,
        verbose_name="매입처", related_name="prices",
    )
    supplier_code = models.CharField("공급사 품번", max_length=100, blank=True)
    amount = models.PositiveBigIntegerField("단가(원)")
    # 네고 전후가 함께 확인된 판매단가에만 표시용 원단가를 기록한다.
    original_amount = models.PositiveBigIntegerField("네고 전 단가(원)", null=True, blank=True)
    effective_on = models.DateField("적용 시작일", default=timezone.localdate)
    is_active = models.BooleanField("사용 여부", default=True)
    reason = models.CharField("변경 사유", max_length=300, blank=True)
    created_at = models.DateTimeField("등록 시각", auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        verbose_name="등록자", related_name="+",
    )

    class Meta:
        """한 행에 판매와 매입을 섞지 않고 업체와 품목별 최신 단가를 빠르게 찾는다."""

        verbose_name = verbose_name_plural = "납품 단가 이력"
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(customer__isnull=False, supplier__isnull=True, supplier_code="")
                    | models.Q(customer__isnull=True, supplier__isnull=False)
                ),
                name="delivery_price_single_party",
            )
        ]
        indexes = [
            models.Index(fields=("customer", "item", "-effective_on", "-id")),
            models.Index(fields=("supplier", "item", "-effective_on", "-id")),
        ]
