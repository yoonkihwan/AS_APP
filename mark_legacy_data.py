"""과거 시스템을 이관할 때만 쓰는 도구다. 기본 동작은 현행 재고 건수 조회다."""

import argparse
import os

import django
from django.db import transaction


@transaction.atomic
def run(*, apply=False):
    """최초 이관 시 명시적으로 요청한 경우에만 세 테이블을 함께 변경한다."""
    from tool_inventory.models import Inventory, InventoryBatch, OutboundBatch

    targets = {
        "재고 이력": Inventory.all_objects.filter(is_legacy=False),
        "입고 묶음": InventoryBatch.objects.filter(is_legacy=False),
        "출고 묶음": OutboundBatch.objects.filter(is_legacy=False),
    }
    # 일부 테이블만 바뀌면 현재 재고와 입출고 내역이 달라지므로 하나의 트랜잭션에서 처리한다.
    return {
        label: rows.update(is_legacy=True) if apply else rows.count()
        for label, rows in targets.items()
    }


def main():
    """일반 실행에서는 변경하지 않으며 전체 이관은 전용 옵션으로 구분한다."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mark-all-as-legacy", action="store_true",
        help="현행 재고와 입출고 묶음 전체를 구 이력으로 이동합니다. 최초 이관에만 사용하세요.",
    )
    args = parser.parse_args()
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "as_project.settings")
    django.setup()
    result = run(apply=args.mark_all_as_legacy)
    print("구 이력으로 전환했습니다." if args.mark_all_as_legacy else "조회만 했습니다. 재고 변경은 없습니다.")
    for label, count in result.items():
        print(f"{label} {count}건")


if __name__ == "__main__":
    main()
