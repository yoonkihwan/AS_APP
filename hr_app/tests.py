"""근태 화면 정리 후에도 과거 근태 기록을 읽을 수 있는지 확인한다."""

from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase

from .models import AttendanceRecord


class AttendanceRetentionTests(TestCase):
    """미사용 메뉴의 비활성화와 기존 자료의 보존을 함께 검증한다."""

    def test_records_remain_without_calendar(self):
        """접속 경로는 닫혀 있고 날짜별 자료는 그대로 읽을 수 있어야 한다."""
        staff = get_user_model().objects.create_user("hr_test", is_staff=True)
        day = date(2025, 2, 1)
        AttendanceRecord.objects.create(user=staff, date=day, memo="보존 시험")
        self.client.force_login(staff)
        self.assertEqual(self.client.get("/hr/api/calendar-events/").status_code, 404)
        self.assertEqual(AttendanceRecord.objects.get(user=staff, date=day).memo, "보존 시험")
