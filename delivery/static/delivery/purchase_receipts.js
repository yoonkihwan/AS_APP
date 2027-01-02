/* 발송일 확인과 실물 입고 선택을 별도로 처리한다. */
export default function mount(signal) {
    const dispatch = document.getElementById("p-dispatch");
    const receive = document.getElementById("receiving");

    // 선택하지 않은 발주서의 날짜는 발송 기록에 포함하지 않는다.
    function checkDispatch() {
        const save = dispatch.querySelector("button[type=submit]");
        if (!save) return;
        save.disabled = !dispatch.querySelector("input[name=orders]:checked");
        for (const box of dispatch.querySelectorAll("input[name=orders]")) {
            dispatch.elements.namedItem("sent_" + box.value).required = box.checked;
        }
    }

    // 품목별로 실제 입고되는 수량과 거래처에 남아 있는 수량을 동시에 표시한다.
    function checkReceipts() {
        const rows = receive.querySelectorAll("[data-receive]");
        let selected = 0;
        let partial = false;
        for (const row of rows) {
            const box = row.querySelector("input[type=checkbox]");
            const input = row.querySelector("input[type=number]");
            input.required = box.checked;
            if (box.checked) selected += 1;
            const remaining = Number(row.dataset.remaining) - (box.checked ? Number(input.value) : 0);
            const progress = row.querySelector("[data-progress]");
            const hasReceipt = Number(row.dataset.received) || (box.checked && Number(input.value));
            row.querySelector("[data-balance]").textContent = remaining.toLocaleString("ko-KR");
            progress.className = remaining ? "d-badge orange" : "d-badge green";
            progress.textContent = remaining ? (hasReceipt ? "부분 입고" : "입고 대기") : "입고 완료";
            if (remaining < 0) progress.textContent = "수량 초과";
            if (box.checked && remaining > 0) partial = true;
        }
        const next = receive.elements.namedItem("next_on");
        next.disabled = !partial;
        next.min = receive.elements.namedItem("received_on").value;
        document.getElementById("p-selection").textContent = "이번 입고 " + selected + "행 선택";
        receive.querySelector("button[type=submit]").disabled = !selected;
    }

    // 체크하면 잔량을 제안하고 수량부터 입력한 경우에도 확인란에 반영한다.
    function setQuantity(event) {
        const row = event.target.closest("[data-receive]");
        if (row) {
            const box = row.querySelector("input[type=checkbox]");
            const input = row.querySelector("input[type=number]");
            if (box === event.target) {
                input.value = box.checked ? row.dataset.remaining : "";
            } else {
                box.checked = input.value !== "";
            }
        }
        checkReceipts();
    }

    if (dispatch) {
        dispatch.addEventListener("input", checkDispatch);
        checkDispatch();
    }
    if (receive) {
        receive.addEventListener("input", setQuantity);
        checkReceipts();
    }
}
