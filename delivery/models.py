"""납품 견적 원본과 품목별 발주, 입고, 거래명세서 이력을 보존한다."""

from uuid import uuid4

from django.conf import settings
from django.db import models
from django.utils import timezone

from .billing_models import InvoiceBatch, InvoiceEntry  # noqa: F401
from .catalog_models import Item, Price, Supplier  # noqa: F401
from .revision_models import Cancellable, DocumentArchive  # noqa: F401
from .source_models import CustomerItem, SupplierItem  # noqa: F401


class SalesAmounts:
    """고객용 문서는 품목 금액 합에 부가세를 한 번만 더한다."""

    @property
    def subtotal(self):
        """문서에 실린 품목의 공급가액을 더한다."""
        return sum(line.amount for line in self.lines.all())

    @property
    def tax(self):
        """검토본의 부가세는 공급가액의 10%에서 원 미만을 버린다."""
        return self.subtotal // 10

    @property
    def total(self):
        """부가세 포함 금액을 표시한다."""
        return self.subtotal + self.tax


class Quote(SalesAmounts, Cancellable):
    """거래처 정보가 바뀌어도 기존 견적서와 명세서의 발행 정보를 유지한다."""

    replaces = models.OneToOneField(
        "self", on_delete=models.PROTECT, related_name="replacement", null=True, blank=True,
    )
    submission = models.UUIDField(default=uuid4, unique=True, editable=False)
    customer = models.ForeignKey("master_data.Company", on_delete=models.PROTECT)
    customer_name = models.CharField(max_length=200)
    representative = models.CharField(max_length=100, blank=True)
    address = models.TextField(blank=True)
    business_number = models.CharField(max_length=20, blank=True)
    department = models.CharField(max_length=100, blank=True)
    title = models.CharField(max_length=150, default="납품 견적")
    terms = models.CharField(max_length=120, default="별도 협의")
    validity = models.CharField(max_length=100, default="견적일로부터 30일")
    lead_time = models.CharField("납품기일 문구", max_length=80, blank=True)
    memo = models.CharField(max_length=500, blank=True)
    quoted_on = models.DateField(default=timezone.localdate)
    due_on = models.DateField(null=True, blank=True)
    is_draft = models.BooleanField(default=False)
    issued_on = models.DateField(null=True, blank=True)
    sent_on = models.DateField(null=True, blank=True)
    confirmed_on = models.DateField(null=True, blank=True)
    tax_on = models.DateField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """신규 업무의 단가와 문서는 전용 권한을 받은 직원만 이용한다."""

        permissions = [("use_delivery", "납품관리와 매입·판매단가 사용")]

    @property
    def number(self):
        """화면과 출력에서 같은 견적번호를 사용한다."""
        return f"Q-{self.quoted_on:%y%m%d}-{self.pk:04d}"


class QuoteLine(models.Model):
    """견적 시점의 품목과 단가를 보존하며 보유분은 이 견적에서만 사용한다."""

    quote = models.ForeignKey(Quote, related_name="lines", on_delete=models.CASCADE)
    item = models.ForeignKey(Item, on_delete=models.PROTECT)
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=100)
    unit = models.CharField(max_length=20)
    spec = models.CharField(max_length=200, blank=True)
    quantity = models.PositiveIntegerField()
    price = models.PositiveBigIntegerField()
    # 거래명세와 정산은 항상 price를 사용하고 이 값은 견적서에서만 표시한다.
    original_price = models.PositiveBigIntegerField(null=True, blank=True)
    on_hand = models.PositiveIntegerField(default=0)

    class Meta:
        """같은 견적에서 공용 품목을 한 번만 집계한다."""

        constraints = [
            models.UniqueConstraint(fields=["quote", "item"], name="delivery_quote_item"),
            models.CheckConstraint(condition=models.Q(quantity__gt=0, on_hand__lte=models.F("quantity")),
                                   name="delivery_quote_quantity"),
        ]
        ordering = ["pk"]

    @property
    def amount(self):
        """견적 행의 공급가액을 계산한다."""
        return self.price * self.quantity

    @property
    def ordered(self):
        """도착하지 않은 물량도 이미 발주한 수량이다."""
        return sum(row.quantity for row in self.order_lines.all() if not row.order.cancelled_at)

    @property
    def to_order(self):
        """이 견적에 배정한 보유분과 기존 발주분을 제외한다."""
        return self.quantity - self.on_hand - self.ordered

    @property
    def received(self):
        """여러 공급사에서 나눠 받은 수량을 합산한다."""
        return sum(row.received for row in self.order_lines.all() if not row.order.cancelled_at)

    @property
    def delivered(self):
        """실제 납품일을 확인한 회차만 실적에 반영한다."""
        return sum(row.quantity for row in self.statement_lines.all()
                   if not row.statement.cancelled_at and row.statement.delivered_on)

    @property
    def unissued(self):
        """명세서 발행 후 납품 대기 중인 수량도 중복 발행에서 제외한다."""
        return self.quantity - sum(row.quantity for row in self.statement_lines.all()
                                   if not row.statement.cancelled_at)

    @property
    def available(self):
        """현재 준비한 수량에서 실납품량을 뺀다."""
        return self.on_hand + self.received - self.delivered

    @property
    def issuable(self):
        """이번 명세서에는 입고가 끝나고 아직 발행하지 않은 물량만 담는다."""
        return max(0, self.on_hand + self.received - (self.quantity - self.unissued))


class PurchaseOrder(Cancellable):
    """공급사별로 발주 당시 전달할 정보와 발송일을 보존한다."""

    quote = models.ForeignKey(Quote, on_delete=models.PROTECT, related_name="orders")
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT)
    supplier_name = models.CharField(max_length=200)
    contact = models.CharField(max_length=100, blank=True)
    email = models.EmailField(blank=True)
    terms = models.CharField(max_length=200, blank=True)
    show_price = models.BooleanField(default=False)
    ordered_on = models.DateField(default=timezone.localdate)
    expected_on = models.DateField(null=True, blank=True)
    place = models.CharField(max_length=200, blank=True)
    memo = models.CharField(max_length=500, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    sent_on = models.DateField(null=True, blank=True)

    @property
    def number(self):
        """같은 날 별도 발행한 주문을 구분한다."""
        return f"PO-{self.ordered_on:%y%m%d}-{self.pk:04d}"

    @property
    def total(self):
        """미확정 단가가 섞이면 일부 금액을 총액으로 표시하지 않는다."""
        values = [row.amount for row in self.lines.all()]
        return None if None in values else sum(values)


class OrderLine(models.Model):
    """공급사 품번과 발주 당시의 매입단가를 원견적 품목에 연결한다."""

    order = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name="lines")
    quote_line = models.ForeignKey(QuoteLine, on_delete=models.PROTECT, related_name="order_lines")
    supplier_code = models.CharField(max_length=100, blank=True)
    quantity = models.PositiveIntegerField()
    price = models.PositiveBigIntegerField(null=True, blank=True)

    @property
    def amount(self):
        """단가가 미등록이면 금액도 미확정으로 남긴다."""
        return self.quantity * self.price if self.price is not None else None

    @property
    def received(self):
        """날짜별 입고를 합산한다."""
        return sum(row.quantity for row in self.receipts.all() if not row.cancelled_at)


class Receipt(Cancellable):
    """부분 입고를 발주 품목별로 쌓으며 기존 툴 재고에는 기록하지 않는다."""

    replaces = models.OneToOneField(
        "self", on_delete=models.PROTECT, related_name="replacement", null=True, blank=True,
    )
    line = models.ForeignKey(OrderLine, on_delete=models.PROTECT, related_name="receipts")
    quantity = models.PositiveIntegerField()
    received_on = models.DateField(default=timezone.localdate)
    location = models.CharField(max_length=200, blank=True)
    memo = models.CharField(max_length=500, blank=True)
    next_on = models.DateField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)


class Statement(SalesAmounts, Cancellable):
    """명세서 발행, 발송, 실물 납품을 회차마다 독립적으로 기록한다."""

    quote = models.ForeignKey(Quote, on_delete=models.PROTECT, related_name="statements")
    issued_on = models.DateField(default=timezone.localdate)
    department = models.CharField(max_length=100, blank=True)
    memo = models.CharField(max_length=500, blank=True)
    sent_on = models.DateField(null=True, blank=True)
    delivered_on = models.DateField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    @property
    def number(self):
        """재출력할 때도 원래 명세서 번호를 유지한다."""
        return f"S-{self.issued_on:%y%m%d}-{self.pk:04d}"


class StatementLine(models.Model):
    """납품 회차별 수량은 분리하고 판매단가는 견적에서 가져온다."""

    statement = models.ForeignKey(Statement, on_delete=models.CASCADE, related_name="lines")
    quote_line = models.ForeignKey(QuoteLine, on_delete=models.PROTECT, related_name="statement_lines")
    quantity = models.PositiveIntegerField()

    class Meta:
        """회차 안에서 중복 행으로 수량이 부풀려지지 않게 한다."""

        constraints = [models.UniqueConstraint(fields=["statement", "quote_line"], name="delivery_statement_row")]

    @property
    def amount(self):
        """다른 매입처에서 받아도 원견적의 판매단가를 사용한다."""
        return self.quantity * self.quote_line.price
