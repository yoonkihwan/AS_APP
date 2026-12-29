"""복원 DB의 현행 재고·구 이력과 대조할 항목을 식별정보 없이 집계한다."""

import json
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connection, transaction
from django.db.models import Count, F, Q

from tool_inventory.models import Inventory, InventoryBatch, OutboundBatch, OutboundTicket, TodoItem


@contextmanager
def read_snapshot() -> Iterator[None]:
    """한 시점의 수량을 대조하고 점검 중 업무 데이터 쓰기를 차단한다."""
    if connection.vendor not in {"postgresql", "sqlite"}:
        raise CommandError("재고 점검은 PostgreSQL과 SQLite에서 지원합니다.")
    if connection.vendor == "postgresql" and not connection.get_autocommit():
        # 기존 트랜잭션의 격리 수준이나 읽기 전용 여부를 임의로 바꾸지 않는다.
        raise CommandError("다른 트랜잭션 밖에서 재고 점검 명령을 단독 실행하세요.")
    with transaction.atomic():
        with connection.cursor() as cursor:
            if connection.vendor == "postgresql":
                # 첫 조회 전에 지정하고 트랜잭션이 끝나면 기존 연결 설정으로 돌아간다.
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                yield
                return

            # SQLite의 읽기 전용 설정은 연결에 남으므로 예외가 생겨도 원래대로 돌린다.
            cursor.execute("PRAGMA query_only")
            was_read_only = cursor.fetchone()[0]
            if not was_read_only:
                cursor.execute("PRAGMA query_only = ON")
            try:
                yield
            finally:
                if not was_read_only:
                    cursor.execute("PRAGMA query_only = OFF")


def inventory_totals(legacy: bool) -> dict[str, int]:
    """실물 한 행을 한 대로 세고 입출고 묶음과 출고 행은 별도로 집계한다."""
    items = Inventory.all_objects.filter(is_legacy=legacy)
    counts = items.aggregate(
        total=Count("pk"),
        stocked=Count("pk", filter=Q(status="재고")),
        shipped=Count("pk", filter=Q(status="출고")),
        tools=Count("tool_id", distinct=True, filter=Q(status="재고")),
        unbatched=Count("pk", filter=Q(batch_id__isnull=True)),
    )
    return {
        "전체 이력": counts["total"],
        "재고 수량": counts["stocked"],
        "출고 수량": counts["shipped"],
        "기타 상태": counts["total"] - counts["stocked"] - counts["shipped"],
        "재고 품목 수": counts["tools"],
        # 입고 묶음이 선택 사항인 과거 기록까지 보존 여부를 확인하되 누락 오류로 단정하지 않는다.
        "입고 묶음 없는 이력": counts["unbatched"],
        "입고 묶음": InventoryBatch.objects.filter(is_legacy=legacy).count(),
        "출고 묶음": OutboundBatch.objects.filter(is_legacy=legacy).count(),
        "출고 행": OutboundTicket.objects.filter(batch__is_legacy=legacy).count(),
    }


def serial_counts() -> tuple[int, int]:
    """현행 재고 중 번호가 없는 장비 수와 두 대 이상에 쓰인 번호의 종류 수를 반환한다."""
    serials = Inventory.objects.filter(status="재고").order_by().values_list("serial", flat=True)
    # 입고와 같은 정규화를 적용한다. 품목이 달라도 같은 번호는 중복이며 빈 번호는 제외한다.
    counts = Counter(Inventory.normalize_serial(value) for value in serials.iterator())
    unnumbered = counts.pop(None, 0)
    return unnumbered, sum(count > 1 for count in counts.values())


def review_counts(duplicates: int, unknown: int) -> dict[str, int]:
    """현행에서 별도 대조가 필요한 항목만 반환한다. 항목 간 같은 장비가 포함될 수 있다."""
    shipped = Inventory.objects.filter(status="출고")
    stock = Inventory.objects.filter(status="재고")
    tickets = OutboundTicket.objects.filter(batch__is_legacy=False)
    # 출고 취소·재출고 후에도 예전 행과 연결이 남는다. 현재 출고 상태로 연결 수를 거르지 않는다.
    quantities = tickets.annotate(linked=Count("inventories"))
    checks = {
        "알 수 없는 상태": unknown,
        "재고 중복 시리얼 종류": duplicates,
        "출고일 누락": shipped.filter(release_date__isnull=True).count(),
        "출고처 누락": shipped.filter(release_company_id__isnull=True).count(),
        "입고일보다 이른 출고": shipped.filter(release_date__lt=F("date")).count(),
        "출고 정보가 남은 재고": stock.filter(
            Q(release_date__isnull=False) | Q(release_company_id__isnull=False)
        ).count(),
        "출고 행 미연결 장비": shipped.filter(outboundticket__isnull=True).count(),
        "수량과 연결 장비 수가 다른 출고 행": quantities.exclude(quantity=F("linked")).count(),
        "구 이력이 연결된 출고 행": tickets.filter(inventories__is_legacy=True).distinct().count(),
        "장비가 없는 입고 묶음": InventoryBatch.objects.filter(
            is_legacy=False, inventories__isnull=True
        ).count(),
        "품목 행이 없는 출고 묶음": OutboundBatch.objects.filter(
            is_legacy=False, tickets__isnull=True
        ).count(),
    }
    return {label: count for label, count in checks.items() if count}


def collect_counts() -> dict[str, dict[str, int]]:
    """복원 전후 비교를 위해 고정된 한글 항목명과 정수만 담는다."""
    current = inventory_totals(legacy=False)
    unnumbered, duplicates = serial_counts()
    current["시리얼 없는 재고"] = unnumbered
    return {
        "현행": current,
        "구 이력": inventory_totals(legacy=True),
        "공유 할 일": {
            "전체": TodoItem.objects.count(),
            "미완료": TodoItem.objects.filter(is_done=False).count(),
        },
        "현행 확인 필요": review_counts(duplicates, current["기타 상태"]),
    }


class Command(BaseCommand):
    """운영과 분리해 복원한 DB에서 입출고 보존 건수를 읽기 전용으로 대조한다."""

    help = "분리된 복원 DB의 재고·구 이력·확인 필요 건수를 조회합니다. 재고를 변경하지 않습니다."
    requires_system_checks = []

    def add_arguments(self, parser) -> None:
        """현장 대조용 JSON 출력을 선택할 수 있게 한다."""
        parser.add_argument("--json", action="store_true", help="동일한 집계를 JSON으로 출력합니다.")

    def handle(self, *args, **options) -> None:
        """집계가 완료된 경우에만 결과를 출력하며 접속 정보와 원본 값은 표시하지 않는다."""
        try:
            with read_snapshot():
                report = collect_counts()
        except DatabaseError:
            # DB 예외에는 서버 주소나 파일 경로, 실제 값이 들어갈 수 있다.
            raise CommandError("재고 조회 실패. 복원 DB의 연결·조회 권한과 테이블을 확인하세요.") from None

        if options["json"]:
            self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
            return
        for section, counts in report.items():
            self.stdout.write(f"[{section}]")
            for name, value in counts.items():
                self.stdout.write(f"  {name} {value}건")
            if not counts:
                self.stdout.write("  해당 항목 없음")
