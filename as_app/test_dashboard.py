"""티켓·부품 모듈 분리 후 집계와 사용자 표시를 확인한다."""

from datetime import date
from unittest.mock import patch

from django.test import TestCase

from master_data.models import Brand, Company, CompanyCategory, Tool

from .dashboard import dashboard_callback
from .forms import PartForm
from .models import ASTicket, HistoricalPart, Part, PartPrice
from .widgets import PartsTableWidget


class DashboardTests(TestCase):
    """대기·출고 구분과 단가 변경 이력을 실제 업무 모델에서 검증한다."""

    @patch("as_app.dashboard.timezone.localdate", return_value=date(2026, 1, 1))
    def test_summary_at_year_boundary(self, localdate):
        """연말을 걸치는 주간 매출에서 미수리 출고를 제외하고 대기 기준일을 포함한다."""
        tool = Tool.objects.create(brand=Brand.objects.create(name="가상 브랜드"), model_name="A")
        company = Company.objects.create(name="가상 거래처")
        status = ASTicket.Status
        for idx, (stage, amount, outbound) in enumerate([
            (status.INBOUND, 0, None),
            (status.HOLD, 0, None),
            (status.SHIPPED, 1000, date(2025, 12, 31)),
            (status.SHIPPED, 2000, date(2026, 1, 1)),
            (status.SHIPPED_UNREPAIRED, 9000, date(2026, 1, 1)),
        ]):
            ASTicket.objects.create(
                company=company, tool=tool, inbound_date=date(2025, 12, 2),
                serial_number=f"QA-{idx}", status=stage, outbound_date=outbound, repair_cost=amount,
            )
        # 카드와 기간별 매출은 각각 한 번만 집계하고 아래 목록은 화면을 그릴 때 불러온다.
        with self.assertNumQueries(2):
            result = dashboard_callback(None, {})
        self.assertEqual([row["metric"] for row in result["kpi"]], [2, 1, 0, 0, 1, 0])
        self.assertEqual([row["amount"] for row in result["revenue_data"]], ["3,000", "2,000", "2,000"])
        self.assertEqual(len(result["long_pending_tickets_list"]), 2)
        self.assertEqual(len(result["recent_shipped"]), 2)

    def test_price_groups_and_history(self):
        """공통 모델 이동 후에도 그룹별 0원과 미설정이 구분되고 부품 이력을 추적한다."""
        part = Part.objects.create(brand=Brand.objects.create(name="가상"), name="부품")
        groups = [CompanyCategory.objects.create(name=f"시험 단가 {i}") for i in range(3)]
        for group, price in zip(groups, [0, 30000]):
            PartPrice.objects.create(part=part, category=group, price=price)
        # 연결된 장비·그룹 목록·단가를 각각 한 번씩 읽는다. 그룹 수에 따라 조회가 늘지 않는다.
        with self.assertNumQueries(3):
            initial = PartForm(instance=part).initial
        self.assertEqual(initial[f"price_group_{groups[0].pk}"], 0)
        self.assertEqual(initial[f"price_group_{groups[1].pk}"], 30000)
        self.assertNotIn(f"price_group_{groups[2].pk}", initial)
        part.name = "품명 변경"
        part.save()
        self.assertEqual(HistoricalPart.objects.filter(id=part.pk).count(), 2)

    def test_parts_widget_escapes_names_and_keeps_selection(self):
        """이름의 기호를 문자로 표시하고 공임을 부품보다 앞에 둔다."""
        widget = PartsTableWidget(
            parts_data={1: {"name": "부품 <A>", "price": None}, 2: {"name": "공임", "part_type": "labor", "price": 0}},
            choices=[(1, "부품"), (2, "공임")],
        )
        html = widget.render("parts", [2])
        self.assertIn("부품 &lt;A&gt;", html)
        self.assertLess(html.index('data-part-id="2"'), html.index('data-part-id="1"'))
        self.assertIn('value="2" checked="checked"', html)
        self.assertIn("0원", html)
        self.assertIn("단가 미설정", html)
