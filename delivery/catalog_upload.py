"""엑셀에서 복사한 판매단가표를 원본 파일 없이 행별 검토하고 신규 항목만 저장한다."""

from collections import Counter

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse

from .catalog_forms import AmountField, PasteForm
from .catalog_models import Item, Price
from .catalog_parties import party_context
from .catalog_prices import add_prices
from .common import delivery_view, render_page


def preview_rows(sheet: str, customer) -> list[dict]:
    """품목명과 단위가 일치하고 중복되지 않는 신규 코드만 선택 가능하게 한다."""
    lines = [[cell.strip() for cell in line.split("\t")] for line in sheet.splitlines() if line.strip()]
    if lines and lines[0][:3] == ["품목코드", "품목명", "단위"]:
        lines.pop(0)
    counts = Counter(line[0].upper() for line in lines)
    items = Item.objects.in_bulk(counts.keys(), field_name="code")
    existing = set(Price.objects.filter(
        customer=customer, item_id__in=[item.pk for item in items.values()],
    ).values_list("item_id", flat=True))
    rows = []
    for index, line in enumerate(lines, start=1):
        code, name, unit, raw = (line + [""] * 4)[:4]
        item = items.get(code.upper())
        row = {"index": index, "code": code, "name": name, "unit": unit, "raw": raw, "item": item}
        if len(line) != 4:
            row["error"] = "열 개수 확인"
        elif not item:
            row["error"] = "공용 품목 미등록"
        elif counts[item.code] > 1:
            row["error"] = "붙여넣은 코드 중복"
        elif item.name != name:
            row["error"] = "품목명 불일치"
        elif item.unit != unit:
            row["error"] = "단위 불일치"
        elif item.pk in existing:
            row["error"] = "기존 단가 유지 · 변경은 단가표에서"
        else:
            try:
                row["amount"] = AmountField().clean(raw)
            except ValidationError:
                row["error"] = "판매단가 확인"
        rows.append(row)
    return rows


@delivery_view
def price_paste(request: HttpRequest) -> HttpResponse:
    """저장 요청에서도 사용자 입력과 DB를 다시 대조하고 선택한 행만 원자적으로 저장한다."""
    ctx = party_context(request, required=True)
    if not ctx["sales"]:
        raise Http404
    form = PasteForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        values = form.cleaned_data
        rows = preview_rows(values["sheet"], ctx["owner"])
        saving = request.POST.get("action") == "save"
        selected = request.POST.getlist("selected")
        entries = {}
        for row in rows:
            row["checked"] = not saving or str(row["index"]) in selected
            if not row.get("error") and row["checked"]:
                entries[row["item"].pk] = (row["amount"], "")
        ctx["rows"] = rows
        if not rows:
            form.add_error("sheet", "판매단가가 포함된 품목 행을 붙여넣으세요.")
        elif saving:
            if not selected or len(entries) != len(selected):
                form.add_error(None, "저장할 수 있는 신규 품목만 선택하세요.")
            else:
                try:
                    add_prices(ctx["owner"], entries, values["effective_on"], request.user, values["reason"])
                except ValidationError as error:
                    form.add_error(None, error)
                else:
                    messages.success(request, f"판매단가 {len(entries)}건을 등록했습니다.")
                    return redirect(reverse("delivery:prices") + "?" + ctx["party_query"])
    return render_page(
        request, "delivery/catalog_paste.html", {**ctx, "form": form},
        title="판매단가 · 엑셀 붙여넣기", section="prices",
    )
