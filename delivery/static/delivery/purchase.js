/* 견적 행별 보유분·추가 발주 수량과 매입처별 예상 금액을 입력 즉시 대조한다. */
export default function mount(signal) {
    const form = document.getElementById("purchase-form");
    if (!form) return;
    const stockRows = [...form.querySelectorAll("[data-stock-row]")];
    const supplierCards = [...form.querySelectorAll("[data-supplier-card]")];
    const issue = document.getElementById("p-issue");
    const priceDay = document.getElementById("price-day");

    // 선택한 견적 행 안에서만 공급사 선택과 잔여 수량을 계산한다.
    function allocations(id) {
        return [...form.querySelectorAll('tr[data-allocation="' + id + '"]')];
    }

    // 구매 전 보유분과 과거 기발주분을 제외한다.
    function needed(id) {
        const stock = form.elements.namedItem("stock_" + id);
        return Number(stock.max) - Number(stock.value);
    }

    // 가격은 정수 원 단위로 곱하고 합산한다. 최종 저장 시 서버 등록가로 재검사한다.
    function calculateRow(row, totals, selected) {
        const select = row.querySelector("select");
        const quantity = row.querySelector("input");
        const option = select.selectedOptions[0];
        const value = Number(quantity.value);
        const count = Number.isInteger(value) && value > 0 ? value : 0;
        const price = BigInt(option.dataset.amount || "0");
        const cost = price * BigInt(count);
        const supplier = option.dataset.supplier;
        select.required = Boolean(quantity.value);
        quantity.required = Boolean(supplier);
        for (const item of select.options) {
            item.disabled = Boolean(item.value && !item.selected && selected.has(item.value));
        }
        row.querySelector("td[data-code]").textContent = option.dataset.code || "—";
        row.querySelector("[data-price]").textContent = supplier ? price.toLocaleString("ko-KR") + "원" : "—";
        row.querySelector("[data-subtotal]").textContent = supplier && count ? cost.toLocaleString("ko-KR") + "원" : "—";
        if (!supplier) return 0;
        totals.set(supplier, (totals.get(supplier) || 0n) + cost);
        return count;
    }

    // 매입처 한 곳에 여러 품목을 배정해도 발주서와 발송용 메모는 하나씩만 노출한다.
    function displaySuppliers(totals) {
        const conditions = document.getElementById("p-conditions");
        if (!conditions) return;
        conditions.hidden = totals.size === 0;
        let sum = 0n;
        for (const card of supplierCards) {
            const key = card.dataset.supplierCard;
            card.hidden = card.disabled = !totals.has(key);
            if (card.hidden) continue;
            const amount = totals.get(key);
            card.querySelector("[data-sum]").textContent = amount.toLocaleString("ko-KR") + "원";
            sum += amount;
        }
        document.getElementById("p-total").textContent = "이번 발주 합계　" + sum.toLocaleString("ko-KR") + "원";
    }

    // 서로 다른 단위의 수량을 한 숫자로 합치지 않고 배정이 끝나지 않은 품목 수를 안내한다.
    function update() {
        const totals = new Map();
        let exceeds = false;
        let pending = 0;
        for (const stock of stockRows) {
            const id = stock.dataset.stockRow;
            const entries = allocations(id);
            const selected = new Set(entries.map(row => row.querySelector("select").value));
            const count = entries.reduce((sum, row) => sum + calculateRow(row, totals, selected), 0);
            const required = needed(id);
            const status = stock.querySelector("[data-count]");
            const add = stock.querySelector("[data-add]");
            if (add) add.disabled = entries.length >= entries[0].querySelector("select").options.length - 1;
            stock.querySelector("[data-needed]").textContent = required.toLocaleString("ko-KR");
            status.className = "d-badge " + (required === count ? "green" : "orange");
            status.textContent = required || count ? count + " / " + required + " 배정" : "발주 불필요";
            if (count > required) {
                status.textContent = (count - required) + " 초과";
                exceeds = true;
            } else if (count < required) {
                pending += 1;
            }
        }
        displaySuppliers(totals);
        const wrongDate = priceDay.value !== form.elements.namedItem("ordered_on").value;
        let message = pending ? "아직 발주가 필요한 품목 " + pending + "종" : "모든 품목 수량 일치";
        if (exceeds) message = "견적 수량보다 많이 배정한 품목을 확인하세요.";
        if (wrongDate) message = "바뀐 발주일로 매입단가를 다시 조회하세요.";
        document.getElementById("p-status").textContent = message;
        if (issue) {
            const changed = [...form.querySelectorAll("input[data-editable]")].some(
                input => input.value !== input.defaultValue
            );
            issue.disabled = wrongDate || exceeds || (!totals.size && !changed);
            issue.textContent = totals.size ? "발주서 " + totals.size + "건 발행" : "보유분 저장";
        }
    }

    // 단일 매입처에서 제안된 수량만 보유분과 연동한다. 직접 입력하거나 해제한 수량은 유지한다.
    function adjustSuggestion(stock) {
        const id = stock.closest("[data-stock-row]").dataset.stockRow;
        const row = allocations(id)[0];
        const quantity = row?.querySelector("input[data-suggested]");
        if (!quantity || !stock.validity.valid) return;
        const remaining = needed(id);
        quantity.value = remaining || "";
        row.querySelector("select").value = remaining ? row.querySelector("option[data-supplier]").value : "";
    }

    // 두 번째 매입처를 추가하면 같은 품목의 남은 수량만 제안한다.
    function onInput(event) {
        const select = event.target;
        if (select.hasAttribute("data-editable")) {
            adjustSuggestion(select);
        } else if (select.hasAttribute("data-suggested")) {
            select.removeAttribute("data-suggested");
        } else if (select.tagName === "SELECT") {
            const row = select.closest("[data-allocation]");
            const id = row.dataset.allocation;
            const quantity = row.querySelector("input");
            quantity.removeAttribute("data-suggested");
            if (!select.value) {
                quantity.value = "";
            } else if (quantity.value === "") {
                const assigned = allocations(id).reduce((sum, item) => sum + Number(item.querySelector("input").value), 0);
                quantity.value = needed(id) > assigned ? needed(id) - assigned : "";
            }
        }
        update();
    }

    // 첫 행은 비워 두고 추가한 배정 행만 삭제할 수 있다.
    function editRows(event) {
        const button = event.target.closest("button");
        if (!button || button.type !== "button") return;
        if (button.hasAttribute("data-add")) {
            const entries = allocations(button.closest("[data-stock-row]").dataset.stockRow);
            const row = entries[0].cloneNode(true);
            row.querySelector("select").value = "";
            row.querySelector("input").value = "";
            row.querySelector("button").textContent = "삭제";
            entries.at(-1).after(row);
            update();
            row.querySelector("select").focus();
        } else if (button.hasAttribute("data-clear")) {
            const row = button.closest("[data-allocation]");
            if (allocations(row.dataset.allocation)[0] === row) {
                row.querySelector("select").value = "";
                row.querySelector("input").value = "";
                row.querySelector("input").removeAttribute("data-suggested");
            } else {
                row.remove();
            }
            update();
        }
    }

    form.addEventListener("input", onInput);
    form.addEventListener("click", editRows);
    priceDay.addEventListener("input", update);
    window.addEventListener("pageshow", update, {signal});
    update();
}
