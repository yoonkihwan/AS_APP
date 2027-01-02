/* 같은 매출처의 발행 원본만 한 번에 저장한다. 서버에서 선택 조건을 재검증한다. */
(() => {
    const form = document.querySelector('form[data-documents]');
    const rows = [...(form?.querySelectorAll('[name=document]') || [])];
    if (!rows.length) return;
    const status = form.querySelector('[data-selection]');
    const original = status.textContent;
    const selectAll = form.querySelector('[data-check-all]');
    const group = new Set(rows.map(row => row.dataset.owner));
    const button = form.querySelector('button[type=submit]');

    /** 업체를 변경한 이력이 있으면 같은 매출처로 조회해도 사업자번호를 구분한다. */
    function sync() {
        const chosen = rows.filter(row => row.checked);
        const first = chosen[0];
        rows.forEach(row => row.disabled = Boolean(first && first.dataset.owner !== row.dataset.owner));
        if (selectAll) {
            selectAll.disabled = group.size > 1;
            selectAll.indeterminate = chosen.length > 0 && chosen.length < rows.length;
            selectAll.checked = chosen.length === rows.length;
        }
        status.textContent = first
            ? first.dataset.label + ' · ' + chosen.length + '건 선택' + (chosen.length > 1 ? ' (ZIP)' : ' (PDF)')
            : original;
        button.disabled = !first;
    }

    /** 전체 선택은 화면에 보이는 한 페이지의 유효한 발행본에만 적용한다. */
    form.addEventListener('change', event => {
        if (event.target === selectAll && group.size === 1) {
            rows.forEach(row => row.checked = selectAll.checked);
        }
        sync();
    });
    window.addEventListener('pageshow', sync);
    sync();
})();
