/** 수리 견적 품목의 선택과 수량을 동기화하고 장비별 예상 청구액을 표시한다. */
document.addEventListener('DOMContentLoaded', function () {
    const widget = document.querySelector('.parts-table-widget');
    const totals = widget?.querySelector('.parts-totals');
    if (!totals) return;
    const free = document.getElementById('id_is_free');
    const rows = [...widget.querySelectorAll('.parts-row')];

    /** 서버처럼 할인 후 원 미만을 버리고 부가세를 따로 계산한다. */
    function recalculate() {
        let total = 0n;
        for (const row of rows) {
            const chosen = row.querySelector('[type=checkbox]').checked;
            const input = row.querySelector('[type=number]');
            row.classList.toggle('selected-row', chosen);
            input.disabled = !chosen;
            input.required = chosen;
            if (chosen && /^\d+$/.test(input.value)) total += BigInt(row.dataset.price) * BigInt(input.value);
        }
        const supply = free?.checked ? 0n : total * 9n / 10n;
        const vat = supply / 10n;
        const price = amount => amount.toLocaleString('ko-KR') + '원';
        totals.textContent = '부품·공임 ' + price(total)
            + (free?.checked ? '   ·   전액 무상' : '   ·   10% 할인')
            + '   ·   공급가액 ' + price(supply) + '   ·   부가세 ' + price(vat)
            + '   ·   청구액 ' + price(supply + vat);
    }

    // 수량 입력 클릭은 체크를 해제하지 않는다. 단가 미설정 행도 선택할 수 없다.
    widget.addEventListener('click', event => {
        const row = event.target.closest('.parts-row');
        if (!row || event.target.closest('input')) return;
        row.querySelector('[type=checkbox]').click();
    });
    widget.addEventListener('input', recalculate);
    widget.addEventListener('change', recalculate);
    free?.addEventListener('change', recalculate);
    recalculate();
});
