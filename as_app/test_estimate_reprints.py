"""현재 양식으로 검토하는 수리 견적과 최초 보관 파일의 분리를 검사한다."""

import json
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from shutil import which
from subprocess import run
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from .models import ASDocument
from .test_admin_workflows import AdminWorkflowCase, Status
from .utils.form_zones import REPAIR


@override_settings(DELIVERY_REVIEW=True, SALES_FORM_DIR="")
class EstimateReprintTests(AdminWorkflowCase):
    """예전 양식으로 발행한 장비를 이력과 견적 등록 양쪽에서 다시 받는다."""

    def setUp(self):
        """편집한 품명과 과거 견적일이 있는 발행 건을 만든다."""
        super().setUp()
        self.ticket_row = self.ticket(status=Status.ESTIMATE_DONE)
        self.ticket_row.ticket_used_parts.create(part=self.part, applied_price=10000, quantity=2)
        self.ticket_row.repair_cost = 19800
        self.ticket_row.save(update_fields=["repair_cost"])
        self.preview = reverse("admin:as_app_estimateticket_estimate_preview")
        self.history = reverse("admin:as_app_as_documents")
        rows = json.loads(self.client.get(self.preview, {"ids": self.ticket_row.pk}).context["tickets_data_json"])
        rows[0]["parts"][0].update(name="확정공임", remark="검수완료")
        self.fields = {"estimate_data": json.dumps(rows)}
        with patch("as_app.utils.pdf_export.generate_custom_pdf_estimate", return_value=BytesIO(b"prior PDF")):
            self.assertEqual(self.download(self.client.post(self.preview, self.fields)), b"prior PDF")
        # 한국 기준으로 다음 해 1월 1일인 UTC 시각을 지정한다.
        ASDocument.objects.update(created_at=datetime(2023, 12, 31, 16, tzinfo=UTC))
        self.doc = ASDocument.objects.get()
        self.url = reverse("admin:as_app_as_pdf", args=[self.doc.pk])

    def download(self, response) -> bytes:
        """화면이 제공한 파일 본문을 끝까지 읽는다."""
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        return b"".join(response.streaming_content)

    def test_existing_estimate_uses_saved_date_and_prices(self):
        """기존 PDF 재출력과 같은 내용의 반복 발행은 과거 내역으로 검토본을 만든다."""
        self.part.name = "변경한부품"
        self.part.save()
        with TemporaryDirectory() as folder, self.settings(SALES_FORM_DIR=folder):
            # 실제 직인이 없는 가짜 양식으로도 수리용 고정 영역 세 군데의 사용을 확인한다.
            for index, area in enumerate(REPAIR):
                Image.new("RGB", (8, 8), (index, 0, 0)).save(Path(folder) / f"{area}.png")
            page = self.client.get(self.history, {"ticket": self.ticket_row.pk})
            self.assertContains(page, "현재 양식 PDF")
            self.assertContains(page, self.url + "?original=1")
            for response in (self.client.get(self.url), self.client.post(self.preview, self.fields)):
                pdf = self.download(response)
                self.assertIn("-review.pdf", response["Content-Disposition"])
                self.assertTrue(pdf.startswith(b"%PDF-"))
                self.assertEqual(pdf.count(b"/Subtype /Image"), 3)
                if which("pdftotext"):
                    data = run(["pdftotext", "-layout", "-", "-"], input=pdf, capture_output=True, check=True)
                    text = "".join(data.stdout.decode().split())
                    for word in ("2024년01월01일", self.doc.number, "확정공임", "검수완료",
                                 "20,000", "18,000", "최종네고가", "검토용", "특기사항"):
                        self.assertIn(word, text)
                    self.assertNotIn(self.part.name, text)
            self.assertEqual(self.download(self.client.get(self.url, {"original": "1"})), b"prior PDF")
        saved = ASDocument.objects.get()
        self.assertEqual((saved.pk, saved.snapshot, bytes(saved.pdf)), (self.doc.pk, self.doc.snapshot, b"prior PDF"))
        self.assertEqual(saved.created_at, self.doc.created_at)

    def test_original_protected_outside_review_and_after_cancellation(self):
        """기본 보관 경로, 취소 이력과 비로그인 상태에서는 현재 양식을 만들지 않는다."""
        for flags in ({"SALES_FORM_DIR": ""}, {"DELIVERY_REVIEW": False, "SALES_FORM_DIR": "sample"}):
            with self.settings(**flags):
                self.assertEqual(self.download(self.client.get(self.url)), b"prior PDF")
                self.assertNotContains(self.client.get(self.history), "현재 양식 PDF")
        with TemporaryDirectory() as folder, self.settings(SALES_FORM_DIR=folder):
            self.assertEqual(self.client.get(self.url).status_code, 503)
            self.assertEqual(self.download(self.client.get(self.url, {"original": 1})), b"prior PDF")
            ASDocument.objects.update(voided_at=timezone.now())
            response = self.client.get(self.url)
            self.assertEqual(self.download(response), b"prior PDF")
            self.assertIn("cancelled-", response["Content-Disposition"])
            self.assertNotContains(self.client.get(self.history), "현재 양식 PDF")
            self.client.logout()
            for args in ({}, {"original": 1}):
                self.assertEqual(self.client.get(self.url, args).status_code, 302)
