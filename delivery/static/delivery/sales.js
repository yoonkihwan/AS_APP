/* 견적과 회차별 명세서의 수량 미리보기. 원 단위 합계는 서버와 같은 순서로 계산한다. */
export default function mount(signal) {
    const form = document.querySelector('#sales-form');
    const money = amount => amount.toLocaleString('ko-KR') + '원';

    /** 입력량이 있는 행만 계산하고 다른 단위끼리는 품목 수만 집계한다. */
    function updateTotals() {
        let total = 0n, count = 0;
        form.querySelectorAll('[data-sale]').forEach(row => {
            const field = row.querySelector('[type=number]');
            const quantity = /^\d+$/.test(field.value) ? BigInt(field.value) : 0n;
            const amount = quantity * BigInt(row.dataset.sale);
            const box = row.querySelector('[type=checkbox]');
            if (box) box.checked = quantity > 0n;
            if (quantity > 0n) count++;
            row.querySelector('[data-amount]').textContent = quantity ? money(amount) : '—';
            total += amount;
        });
        if (!form.querySelector('[data-total]')) return;
        form.querySelector('[data-count]').textContent = count + '개 품목';
        form.querySelector('[data-subtotal]').textContent = money(total);
        form.querySelector('[data-tax]').textContent = money(total / 10n);
        form.querySelector('[data-total]').textContent = money(total + total / 10n);
    }

    let revision = 0;
    const quantities = new Map();
    let owner = form.elements.customer?.value;

    /** 빠르게 매출처를 바꾼 경우 먼저 보낸 요청의 결과가 새 표를 덮지 않게 한다. */
    async function reloadItems(savedLines = null) {
        const current = ++revision;
        const query = new URLSearchParams({customer: form.elements.customer.value, on: form.elements.quoted_on.value});
        const container = document.querySelector('#sales-items');
        // 견적일에 따라 단가 이력 번호가 바뀌므로 같은 매출처에서만 공용 품목 번호로 수량을 복원한다.
        if (savedLines || owner !== form.elements.customer.value) {
            owner = form.elements.customer.value;
            quantities.clear();
            // 견적 복귀 시 서버 원본의 선택을 덧붙이지 않고 수정 중 사용자가 남긴 수량만 복원한다.
            savedLines?.forEach(line => quantities.set(line.item, line.quantity));
        } else {
            container.querySelectorAll('[data-item]').forEach(row => {
                const value = row.querySelector('[type=number]').value;
                if (Number(value) > 0) quantities.set(row.dataset.item, value);
                else quantities.delete(row.dataset.item);
            });
        }
        const actions = form.querySelectorAll('button[name=action]');
        actions.forEach(button => button.disabled = true);
        form.dataset.catalogState = 'loading';
        container.textContent = '단가표를 불러오는 중입니다.';
        try {
            const response = await fetch(form.dataset.quote + '?' + query, {signal});
            if (!response.ok || response.redirected) throw new Error();
            const content = await response.text();
            if (current !== revision) return;
            container.innerHTML = content;
            let missing = quantities.size;
            container.querySelectorAll('[data-item]').forEach(row => {
                if (!quantities.has(row.dataset.item)) return;
                row.querySelector('[type=number]').value = quantities.get(row.dataset.item);
                missing--;
            });
            if (missing && !savedLines) {
                const notice = document.createElement('div');
                notice.className = 'd-note';
                notice.textContent = '선택한 날짜에 단가가 없는 ' + missing + '개 품목이 제외됐습니다. 저장 전 품목을 확인하세요.';
                container.prepend(notice);
            }
            updateTotals();
            form.dataset.catalogState = 'ready';
            actions.forEach(button => button.disabled = false);
            return true;
        } catch {
            if (current === revision) {
                form.dataset.catalogState = 'error';
                container.textContent = '단가표를 불러오지 못했습니다. 새로고침한 뒤 다시 시도하세요.';
            }
        }
    }

    /** 대량 단가표는 표시만 좁힌다. 숨긴 행도 입력 수량과 합계에 포함한다. */
    function filterItems() {
        const search = form.querySelector('#item-filter');
        const toggle = form.querySelector('#chosen-only');
        if (!search || !toggle) return;
        const chosen = toggle.getAttribute('aria-pressed') === 'true';
        const term = search.value.trim().toLowerCase();
        let visible = 0;
        const rows = form.querySelectorAll('[data-sale]');
        for (const row of rows) {
            const content = [1, 2, 3].map(i => row.cells[i].textContent).join(' ').toLowerCase();
            row.hidden = !content.includes(term) || (chosen && !row.querySelector('[name=rate]').checked);
            if (!row.hidden) visible++;
        }
        form.querySelector('[data-visible-count]').textContent = visible + ' / ' + rows.length + '개 품목';
        form.querySelector('[data-no-match]').hidden = Boolean(visible);
    }

    /** 선택 항목 전체를 검토할 때 검색어 때문에 다른 행이 가려지지 않게 한다. */
    form.addEventListener('click', event => {
        if (event.target.id !== 'chosen-only') return;
        const toggle = event.target;
        const showChosen = toggle.getAttribute('aria-pressed') !== 'true';
        toggle.setAttribute('aria-pressed', String(showChosen));
        toggle.textContent = showChosen ? '전체 품목 보기' : '선택한 품목만';
        form.querySelector('#item-filter').value = '';
        filterItems();
    });

    /** 체크와 수량의 입력 순서에 관계없이 같은 품목을 선택한다. */
    form.addEventListener('input', event => {
        const field = event.target;
        if (field.id === 'item-filter') {
            filterItems();
        } else if (field.type === 'checkbox') {
            field.closest('tr').querySelector('[type=number]').value = field.checked ? 1 : '';
            updateTotals();
            filterItems();
        } else if (field.type === 'number') updateTotals();
    });
    if (form.dataset.quote) {
        form.elements.customer.addEventListener('change', () => reloadItems());
        form.elements.quoted_on.addEventListener('change', () => reloadItems());
        // 단가표가 커져도 고른 품목만 전송해 Django의 요청 필드 수 제한을 지킨다.
        form.addEventListener('formdata', event => {
            form.querySelectorAll('[name=rate]:not(:checked)').forEach(box => {
                event.formData.delete('qty_' + box.value);
            });
        });
    }
    form.addEventListener('keydown', event => {
        if (event.target.id === 'item-filter' && event.key === 'Enter') event.preventDefault();
    });
    updateTotals();
    if (form.dataset.quote) window.quoteDraft?.restore(reloadItems);
}
