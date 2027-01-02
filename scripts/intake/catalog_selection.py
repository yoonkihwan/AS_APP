"""엑셀·PDF에서 대조한 품목 행으로 검토용 업체별 단가를 선정한다. 영업 거래는 만들지 않는다."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from unicodedata import normalize


def key(text: str) -> str:
    """대소문자와 공백 차이만 무시한다. 품번 구두점, 단위와 모델 접미사는 보존한다."""
    return "".join(normalize("NFC", text).upper().split())


def product(row: dict) -> tuple:
    """품명만 일치하거나 규격만 일치하는 다른 제품을 합치지 않는다."""
    return tuple(key(row[name]) for name in ("name", "spec", "unit"))


@dataclass(frozen=True)
class Decision:
    """최근에 본 날짜와 단가를 채택한 문서의 작성일을 각각 보존한다."""

    observed_on: date
    row: dict | None
    conflict: bool = False
    original: int | None = None


def _valid(row: dict) -> bool:
    """빈 단가나 대시를 0원으로 바꾸지 않는다. 합계만 있는 협상가도 배분하지 않는다."""
    amount = row["amount"]
    if type(amount) is not int or not 0 < amount < 2**63:
        return False
    if row["kind"] == "order":
        return True
    if row["kind"] == "quote" and row.get("phase") not in {
        "negotiated_pair", "negotiated_columns", "negotiated_final",
    }:
        return False
    return type(row["qty"]) is int and row["qty"] > 0 and row["qty"] * amount == row["row_total"]


def select_price(rows: list[dict]) -> Decision:
    """신뢰할 수 있는 최근 명세를 우선하고 없을 때만 최근 품목별 최종 견적 단가를 쓴다."""
    observed = date.fromisoformat(max(r["date"] for r in rows))
    valid = [r for r in rows if _valid(r)]
    if not valid:
        return Decision(observed, None)
    target = [r for r in valid if r["kind"] == "statement"] or valid
    day = max(r["date"] for r in target)
    latest = [r for r in target if r["date"] == day]
    # 같은 날 가격이 다른 문서는 파일명·시트 순서로 우선순위를 정할 수 없다.
    if len({r["amount"] for r in latest}) > 1:
        return Decision(observed, None, conflict=True)
    chosen = min(latest, key=lambda r: r["source"])
    # 이전 거래의 할인 조건을 다른 명세에 전용하지 않는다.
    prices = {r.get("original_amount") for r in latest} if chosen["kind"] == "quote" else set()
    original = next(iter(prices)) if len(prices) == 1 else None
    if type(original) is not int or not 0 < original < 2**63:
        original = None
    return Decision(observed, chosen, original=original)


def prepare(rows: list[dict], today: date) -> tuple[dict, dict, dict]:
    """거래처의 동일 상호에 등록번호가 여럿이면 날짜만 보고 병합하지 않는다."""
    products, by_number, groups = {}, defaultdict(set), defaultdict(list)
    profiles = {}
    for row in sorted(rows, key=lambda r: r["date"]):
        if date.fromisoformat(row["date"]) > today:
            raise ValueError("미래 일자가 포함되어 있습니다.")
        sale = row["kind"] != "order"
        party = row["customer" if sale else "supplier"].strip()
        identity = product(row)
        if row["kind"] not in {"statement", "quote", "order"} or not party or not all(identity):
            raise ValueError("작성 양식과 업체·품목의 필수 정보를 확인하세요.")
        if sale and row.get("business_number"):
            by_number[party].add(row["business_number"])
            if row.get("address") and row.get("representative"):
                fields = (row["business_number"], row["representative"], row["address"])
                if party not in profiles or profiles[party][0] != row["date"]:
                    profiles[party] = (row["date"], set())
                profiles[party][1].add(fields)
        products[identity] = row
        groups[sale, party, identity].append(row)
    if any(len(numbers) != 1 for numbers in by_number.values()):
        raise ValueError("이름이 같고 등록번호가 다른 업체가 있습니다.")
    if any(len(fields) != 1 for day, fields in profiles.values()):
        raise ValueError("가장 최근 문서의 같은 날 업체 정보가 다릅니다.")
    decisions = {k: select_price(values) for k, values in groups.items() if not k[0] or k[1] in profiles}
    return products, {name: next(iter(fields)) for name, (_, fields) in profiles.items()}, decisions
