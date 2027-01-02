/* 같은 업체의 유상분만 묶도록 돕는다. 실제 저장 전 검증과 금액 계산은 서버에서 다시 한다. */
export default function mount(signal) {
    const form = document.querySelector('#billing-form');
    const month = document.querySelector('.c-filters [name=month]');
    month.addEventListener('change', () => {
        document.querySelector('.c-filters [name=through]').min = month.value;
    });
    const rows = [...form.querySelectorAll('input[name=row]')];
    if (!rows.length) return;
    const all = document.querySelector('#billing-all');
    const total = document.querySelector('#bill-total');
    const note = document.querySelector('#bill-note');
    const initial = [total.textContent, note.textContent];
    const money = n => n.toLocaleString('ko-KR') + '원';

    /** 한 업체만 선택할 수 있게 하고, 부가세는 각 원문서의 세액 그대로 합한다. */
    function recalculate() {
        const selected = rows.filter(box => box.checked);
        const first = selected[0]?.dataset;
        rows.forEach(box => box.disabled = Boolean(first && box.dataset.owner !== first.owner));
        form.querySelector('button').disabled = !first;
        if (all) {
            all.indeterminate = selected.length > 0 && selected.length !== rows.length;
            all.checked = selected.length === rows.length;
        }
        let supply = 0n, vat = 0n, latest = '';
        for (const {dataset: row} of selected) {
            supply += BigInt(row.supply);
            vat += BigInt(row.vat);
            if (row.day > latest) latest = row.day;
        }
        form.elements.issued_on.min = latest;
        total.textContent = first ? first.name + ' · ' + selected.length + '건 합계 ' + money(supply + vat) : initial[0];
        note.textContent = first ? '공급가액 ' + money(supply) + ' · 부가세 ' + money(vat) + ' · 실제 발급 없이 확인만 기록합니다.' : initial[1];
    }

    form.addEventListener('change', event => {
        if (event.target === all) rows.forEach(box => box.checked = all.checked);
        recalculate();
    });
    // 많은 건을 골라도 HTTP 필드 제한에 걸리지 않게 선택한 식별자만 묶어 전송한다.
    form.addEventListener('formdata', event => {
        const data = event.formData;
        data.set('selection', JSON.stringify(data.getAll('row')));
        data.delete('row');
    });
    window.addEventListener('pageshow', recalculate, {signal});
    recalculate();
}
