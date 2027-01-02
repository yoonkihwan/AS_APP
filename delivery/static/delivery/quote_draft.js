/* 업무를 전환할 때 이 브라우저에 납품 견적 입력을 남기고 복귀 시 등록 단가를 다시 조회한다. */
export default function mount(signal) {
    const workspace = document.querySelector('[data-workspace]')?.dataset.workspace;
    const form = document.querySelector('#sales-form[data-quote]');
    if (!workspace || !form) return;
    const key = workspace + ':quote:' + location.pathname;
    const notice = document.getElementById('quote-draft-notice');
    const names = ['customer', 'quoted_on', 'due_on', 'department', 'title', 'terms', 'validity', 'lead_time', 'memo'];
    // 단가 누락 안내를 확인하러 다른 업무에 다녀와도 이전 수량이 사라지지 않게 한다.
    let unavailable = [];
    form.elements.customer.addEventListener('change', () => { unavailable = []; });

    /** 브라우저에 보관했던 문자열은 모두 일반 텍스트로만 표시한다. */
    function inform(text) {
        notice.querySelector('[data-quote-message]').textContent = text;
        notice.hidden = false;
    }

    /** 서버에 저장한 견적과 다른 견적의 입력은 유지하고 현재 양식의 미저장 내용만 지운다. */
    function discard() {
        if (!window.confirm('이 견적에서 저장하지 않은 입력을 지울까요? 저장한 견적은 그대로 유지됩니다.')) {
            return false;
        }
        try {
            sessionStorage.removeItem(key);
            return true;
        } catch {
            inform('이전 입력을 지우지 못했습니다. 브라우저 저장소 설정을 확인해 주세요.');
            return false;
        }
    }

    /** 제출 번호, CSRF 토큰과 가격은 보관하지 않는다. 단가 이력 번호는 변경 여부를 대조할 때만 쓴다. */
    function capture() {
        if (['loading', 'error'].includes(form.dataset.catalogState)) return false;
        // 입력 중인 숫자와 날짜를 브라우저가 공백으로 넘기면 이동 전에 다시 확인받는다.
        for (const field of form.querySelectorAll('input[type=date], input[type=number]')) {
            if (field.validity.badInput) return false;
        }
        const values = Object.fromEntries(names.map(name => [name, form.elements[name].value]));
        const lines = [];
        const visibleItems = new Set();
        for (const row of form.querySelectorAll('[data-item]')) {
            visibleItems.add(row.dataset.item);
            const quantity = row.querySelector('[type=number]').value;
            if (!quantity) continue;
            lines.push({item: row.dataset.item, quantity, rate: row.querySelector('[name=rate]').value});
        }
        lines.push(...unavailable.filter(line => !visibleItems.has(line.item)));
        try {
            sessionStorage.setItem(key, JSON.stringify({values, lines, revision: form.elements.revision.value}));
            return true;
        } catch {
            return false;
        }
    }

    /** 충돌이 나면 최신 견적을 보존하고 이전에 입력하던 내용을 대조할 수 있게 한다. */
    function showPrevious({values, lines}) {
        const details = document.createElement('details');
        const summary = document.createElement('summary');
        summary.textContent = '이전 입력 보기';
        details.append(summary);
        for (const name of names) {
            if (!values[name]) continue;
            const field = form.elements[name];
            const value = name === 'customer'
                ? [...field.options].find(option => option.value === values[name])?.text || '사용할 수 없는 매출처'
                : values[name];
            const entry = document.createElement('div');
            entry.textContent = field.labels[0].firstChild.textContent + ' · ' + value;
            details.append(entry);
        }
        const itemNames = new Map([...form.querySelectorAll('[data-item]')].map(
            row => [row.dataset.item, row.cells[1].textContent + ' (' + row.cells[2].textContent + ')']
        ));
        for (const line of lines) {
            const entry = document.createElement('div');
            const name = itemNames.get(line.item) || '품목 번호 ' + line.item;
            entry.textContent = name + ' · 수량 ' + line.quantity;
            details.append(entry);
        }
        notice.append(details);
    }

    /** 세션 저장소를 신뢰하지 않고 현재 페이지에서 제공한 선택지와 서버의 최종 수정 시각을 대조한다. */
    async function restore(reloadItems) {
        if (form.dataset.restored) return;
        let draft;
        try {
            draft = JSON.parse(sessionStorage.getItem(key));
        } catch (error) {
            if (error instanceof SyntaxError) inform('이전 입력을 읽지 못했습니다. 견적 내용을 확인해 주세요.');
            return;
        }
        if (!draft) return;
        const {values, lines, revision} = draft;
        // 납품기일 문구 추가 전에 보관한 기존 견적도 이어 쓸 수 있게 한다.
        if (values && typeof values === 'object' && values.lead_time === undefined) values.lead_time = '';
        if (!names.every(name => typeof values?.[name] === 'string') || !Array.isArray(lines)
            || !lines.every(line => typeof line?.item === 'string' && typeof line.quantity === 'string'
                && typeof line.rate === 'string')) {
            inform('이전 입력을 읽지 못했습니다. 견적 내용을 확인해 주세요.');
            return;
        }
        if (revision !== form.elements.revision.value) {
            inform('다른 화면에서 견적이 변경되어 최신 저장 내용을 표시합니다. 이전 입력과 대조해 주세요.');
            showPrevious(draft);
            return;
        }
        if (![...form.elements.customer.options].some(option => option.value === values.customer)) {
            inform('이전에 선택한 매출처를 사용할 수 없습니다. 매출처를 다시 선택해 주세요.');
            showPrevious(draft);
            return;
        }

        const requested = new URLSearchParams(location.search).get('customer');
        form.dataset.restored = 'true';
        names.forEach(name => form.elements[name].value = values[name]);
        if (!await reloadItems(lines)) {
            if (form.dataset.catalogState === 'error') {
                inform('입력한 품목의 단가를 확인하지 못했습니다. 저장 전 매출처와 품목을 확인하세요.');
            }
            return;
        }

        // 최신 단가 이력으로 금액을 다시 계산한 후 단가 변경과 품목 누락을 구분해 알린다.
        const current = new Map([...form.querySelectorAll('[data-item]')].map(
            row => [row.dataset.item, row.querySelector('[name=rate]').value]
        ));
        unavailable = lines.filter(line => !current.has(line.item));
        const missing = unavailable.length;
        const changed = lines.filter(line => current.has(line.item) && current.get(line.item) !== line.rate).length;
        const messages = ['작성 중인 견적을 불러왔습니다.'];
        if (requested && requested !== values.customer) {
            messages.push('새로 선택한 매출처와 달라서 작성 중이던 견적의 매출처를 유지했습니다.');
        }
        if (changed) messages.push('단가 이력이 바뀐 ' + changed + '개 품목의 금액을 다시 계산했습니다.');
        if (missing) messages.push('단가가 없는 품목 ' + missing + '개는 제외했습니다. 이전 수량을 확인해 주세요.');
        messages.push('저장 전 수량과 금액을 확인하세요.');
        inform(messages.join(' '));
        if (missing) showPrevious(draft);
    }

    window.quoteDraft = {capture, restore, discard};
    signal.addEventListener('abort', () => { delete window.quoteDraft; }, {once: true});
}
