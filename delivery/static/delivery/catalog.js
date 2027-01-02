/** 선택한 거래처의 단가표와 신규 단가 등록 행의 표시를 갱신한다. */
export default function mount(signal) {
    const owner = document.querySelector('.delivery select[data-owner]');
    const displayedOwner = owner?.value;
    // 선택을 지운 경우에도 이전 업체의 가격·수정 링크를 비우고, 조회가 거절되면 표시 중인 업체를 복원한다.
    owner?.addEventListener('change', () => {
        if (!owner.form.reportValidity()) {
            owner.value = displayedOwner;
            return;
        }
        owner.form.requestSubmit();
    });

    const form = document.querySelector('.catalog-register');
    if (!form) return;
    const count = form.querySelector('[data-count]');
    const name = count.textContent;
    const checks = form.querySelectorAll('input[name="selected"]:enabled');

    /** 선택 수는 표시용이며 저장 요청에서는 업체, 품목 코드와 금액을 다시 검증한다. */
    function refresh() {
        const n = form.querySelectorAll('input[name="selected"]:checked').length;
        count.textContent = name + ' · 선택 ' + n + '개';
        for (const check of checks) {
            const label = check.closest('tr').querySelector('[data-state]');
            if (!label) continue;
            label.textContent = check.checked ? '등록 예정' : '미등록';
            label.classList.toggle('gray', !check.checked);
        }
    }

    // 단가를 직접 입력하면 해당 품목도 선택한다.
    form.addEventListener('input', event => {
        if (event.target.matches('input[name^="amount_"]')) {
            event.target.closest('tr').querySelector('input[name="selected"]').checked = !!event.target.value;
        }
        refresh();
    });

    // 붙여넣은 내용이 달라졌다면 이전 행 번호로 저장하지 않도록 재검토를 유도한다.
    const preview = form.querySelector('[data-preview]');
    if (preview) {
        form.querySelector('textarea').addEventListener('input', () => {
            preview.hidden = true;
            form.querySelector('button[value="save"]').disabled = true;
            count.textContent = '변경한 입력 내용을 다시 검토하세요.';
        });
    }
    refresh();
}
