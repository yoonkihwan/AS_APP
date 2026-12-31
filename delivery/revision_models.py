"""납품 문서와 입고를 삭제하지 않고 취소 근거와 최초 출력 파일을 보관한다."""

from django.conf import settings
from django.db import models


class Cancellable(models.Model):
    """한 번 취소된 행은 재사용하지 않고 새 번호의 후속 거래를 발행한다."""

    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
    )
    cancel_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        """서로 다른 원장의 취소 정보를 각각 원본에 보관한다."""

        abstract = True


class DocumentArchive(models.Model):
    """출력 형식이 변해도 최초 발행한 파일을 그대로 다시 꺼낼 수 있도록 보관한다."""

    quote = models.OneToOneField(
        "Quote", on_delete=models.PROTECT, related_name="document_archive", null=True, blank=True,
    )
    order = models.OneToOneField(
        "PurchaseOrder", on_delete=models.PROTECT, related_name="document_archive", null=True, blank=True,
    )
    statement = models.OneToOneField(
        "Statement", on_delete=models.PROTECT, related_name="document_archive", null=True, blank=True,
    )
    content = models.BinaryField()
    captured_at = models.DateTimeField(auto_now_add=True)
    at_issue = models.BooleanField(default=True)

    class Meta:
        """파일 한 건은 하나의 문서에만 연결해 다른 업체의 원본이 잘못 섞이지 않게 한다."""

        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(quote__isnull=False, order__isnull=True, statement__isnull=True)
                    | models.Q(quote__isnull=True, order__isnull=False, statement__isnull=True)
                    | models.Q(quote__isnull=True, order__isnull=True, statement__isnull=False)
                ),
                name="delivery_archived_document",
            )
        ]
