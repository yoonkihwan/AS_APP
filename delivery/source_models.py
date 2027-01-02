"""단가가 빠진 과거 발주서도 품목별 매입처를 확인할 수 있도록 연결한다."""

from django.db import models

from .catalog_models import Item, Supplier


class SupplierItem(models.Model):
    """발주서에 함께 나온 매입처와 품목을 보관한다. 가격이나 주문 가능 여부는 단가표에서 조회한다."""

    supplier = models.ForeignKey(
        Supplier, on_delete=models.PROTECT, related_name="observed_items", verbose_name="매입처",
    )
    item = models.ForeignKey(
        Item, on_delete=models.PROTECT, related_name="observed_suppliers", verbose_name="품목",
    )
    supplier_code = models.CharField("공급사 품번", max_length=100, blank=True)
    observed_on = models.DateField("최근 발주서 작성일")

    class Meta:
        """과거 증빙이 여러 건이어도 같은 매입처와 품목은 한 번만 연결한다."""

        constraints = [
            models.UniqueConstraint(fields=("supplier", "item"), name="delivery_supplier_item_unique"),
        ]


class CustomerItem(models.Model):
    """매출 문서에 등장한 업체별 품목을 보존하고 가격이 확인된 행만 단가표와 견적에 사용한다."""

    customer = models.ForeignKey(
        "master_data.Company", on_delete=models.PROTECT, related_name="observed_items", verbose_name="매출처",
    )
    item = models.ForeignKey(
        Item, on_delete=models.PROTECT, related_name="observed_customers", verbose_name="품목",
    )
    observed_on = models.DateField("최근 매출 문서 작성일")

    class Meta:
        """동일한 매출처와 품목은 다른 날짜의 문서에서도 한 번만 연결한다."""

        constraints = [
            models.UniqueConstraint(fields=("customer", "item"), name="delivery_customer_item_unique"),
        ]
