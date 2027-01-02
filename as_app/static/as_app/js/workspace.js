/* 같은 브라우저 탭의 열린 업무만 기억한다. 거래는 돌아갈 때 원장에서 다시 조회한다. */
(() => {
    const root = document.querySelector('[data-workspace]');
    const scope = root?.dataset.workspace;

    /** 로그아웃하거나 다른 계정으로 접속하면 이 앱에서 남긴 이전 작업만 비운다. */
    function clearPrior(keep) {
        try {
            for (const key of Object.keys(sessionStorage)) {
                if (key.startsWith('as-work:') && !key.startsWith(keep + ':')) sessionStorage.removeItem(key);
            }
        } catch { /* 브라우저 저장소가 차단돼도 기본 메뉴는 동작한다. */ }
    }
    clearPrior(scope);
    if (!scope) return;
    const strip = root.querySelector('[data-work-tabs]');
    const catalog = JSON.parse(document.getElementById('work-pages').textContent);
    const key = scope + ':tabs';
    const page = root.dataset.page;
    const quote = document.querySelector('#sales-form[data-quote]');
    const current = {page, ref: root.dataset.ref || '', query: filters(location.search)};
    const isQuote = item => ['delivery:new', 'delivery:edit'].includes(item.page);
    const same = (a, b) => a.page === b.page && a.ref === b.ref;
    const draftKey = item => scope + ':quote:' + path(item);
    let tabs = [];
    const edited = new Set();
    let leaving = false;

    /** 업무 필터만 복원한다. 로그인 경로, 바코드 인수, 폼 제출 정보는 남기지 않는다. */
    function filters(search) {
        const query = new URLSearchParams();
        for (const [name, value] of new URLSearchParams(search)) {
            if (/^(q|o|p|page|pending_page|start|end|state|month|customer|supplier|tax|through|order|kind|tab|on|ordered_on|mf_\w+)$/.test(name)) {
                query.append(name, value);
            }
        }
        return query.toString();
    }

    /** 서버가 내려준 허용 페이지와 숫자 식별자로만 주소를 만든다. */
    function valid(item) {
        if (!item || !Object.hasOwn(catalog, item.page) || typeof item.query !== 'string') return false;
        return catalog[item.page].url.includes('{id}') ?
            typeof item.ref === 'string' && /^[1-9]\d{0,18}$/.test(item.ref) : item.ref === '';
    }

    /** URL을 외부에서 직접 받지 않고 해당 업무의 조회 경로를 사용한다. */
    function path(item) {
        return catalog[item.page].url.replace('{id}', item.ref);
    }

    /** 단일 견적은 탭 단위로 두고, 목록은 같은 메뉴에서 마지막으로 조회한 조건을 사용한다. */
    function remember() {
        try {
            const saved = JSON.parse(sessionStorage.getItem(key));
            if (Array.isArray(saved)) tabs = saved.filter(valid);
            // 같은 탭에서 전송했고 서버의 성공 안내까지 받은 견적만 정리한다.
            const pending = sessionStorage.getItem(scope + ':sending');
            const results = (root.dataset.results || '').split(' ');
            if (pending && results.includes('saved-quote-' + pending)) {
                tabs = tabs.filter(item => {
                    if (!isQuote(item) || (item.ref || 'new') !== pending) return true;
                    sessionStorage.removeItem(draftKey(item));
                    return false;
                });
            }
            sessionStorage.removeItem(scope + ':sending');
            if (valid(current)) {
                const index = tabs.findIndex(item => same(item, current));
                if (index >= 0) tabs[index] = current;
                else tabs.push(current);
            }
            // 작성 중인 견적은 오래 열어둔 경우에도 자동으로 닫지 않는다.
            while (tabs.length > 12) {
                const index = tabs.findIndex(item => !same(item, current) && !hasDraft(item));
                if (index < 0) break;
                tabs.splice(index, 1);
            }
            save();
        } catch { tabs = []; }
    }

    /** 개인 브라우저에 경로 이름과 조회 조건만 남긴다. */
    function save() {
        try { sessionStorage.setItem(key, JSON.stringify(tabs)); }
        catch { return false; }
        return true;
    }

    /** 서버가 아직 발행하지 않은 견적의 임시 입력만 확인한다. */
    function hasDraft(item) {
        try { return isQuote(item) && Boolean(sessionStorage.getItem(draftKey(item))); }
        catch { return false; }
    }

    /** 같은 이름의 AS와 납품 화면을 구별하며 거래처명 등은 표시하지 않는다. */
    function label(item) {
        const info = catalog[item.page];
        const duplicate = Object.values(catalog).some(other => other.label === info.label && other.area !== info.area);
        const prefix = duplicate ? info.area.replace(' 관리', '') + ' · ' : '';
        return prefix + info.label + (item.ref ? ' #' + item.ref : '');
    }

    /** 상단 업무 메뉴나 탭을 누를 때만 영업 입력을 현재 브라우저에서 이어 쓰게 한다. */
    function prepare() {
        if (edited.has(quote) && window.quoteDraft?.capture() && save()) allowOnce();
    }

    /** 새 페이지가 로드되지 않으면 이탈 방지 기능을 다시 적용한다. */
    function allowOnce() {
        leaving = true;
        setTimeout(() => { leaving = false; }, 1500);
    }

    /** 원래 메뉴를 다시 열 때도 현재 권한과 원장 상태를 서버가 재검사한다. */
    function open(item) {
        prepare();
        const args = filters(item.query);
        location.assign(path(item) + (args ? '?' + args : ''));
    }

    /** 에이전트가 자동으로 채운 시리얼·출고 선택도 수동 업무 전환 전에 확인한다. */
    function unsaved() {
        if (edited.size) return true;
        if (page === 'tool_admin:tool_inventory_outboundbatch_add') {
            return Boolean(document.querySelector('[data-serial]:checked'));
        }
        if (page === 'tool_admin:tool_inventory_inventorybatch_add') {
            return [...document.querySelectorAll('input[name$="-serial"]')].some(field => field.value.trim());
        }
        return false;
    }

    /** 수정 중인 탭만 폐기 여부를 확인하고, 현재 작업을 닫으면 인접한 작업으로 이동한다. */
    function close(item) {
        const active = same(item, current);
        const index = tabs.indexOf(item);
        if ((active && unsaved() || hasDraft(item)) &&
            !window.confirm('저장하지 않은 입력을 지우고 이 작업을 닫을까요?')) return;
        if (isQuote(item)) sessionStorage.removeItem(draftKey(item));
        tabs.splice(index, 1);
        save();
        if (!active) return render();
        edited.clear();
        allowOnce();
        if (tabs.length) open(tabs[Math.min(index, tabs.length - 1)]);
        else location.assign('/');
    }

    /** 탭 이름과 닫기 버튼에 독립적인 키보드 초점을 제공한다. */
    function render() {
        strip.replaceChildren();
        strip.hidden = !tabs.length;
        for (const item of tabs) {
            const active = same(item, current);
            const group = document.createElement('div');
            const select = document.createElement('button');
            const remove = document.createElement('button');
            group.className = 'work-tab';
            group.classList.toggle('is-active', active);
            group.classList.toggle('is-edited', active && edited.size > 0 || hasDraft(item));
            select.type = remove.type = 'button';
            select.textContent = label(item);
            select.title = catalog[item.page].area + ' · ' + catalog[item.page].label;
            if (active) select.setAttribute('aria-current', 'page');
            else select.addEventListener('click', () => open(item));
            remove.setAttribute('aria-label', label(item) + ' 작업 닫기');
            remove.textContent = '×';
            remove.addEventListener('click', () => close(item));
            group.append(select, remove);
            strip.append(group);
        }
        reveal(strip, strip.querySelector('.is-active'));
    }

    /** 휴대폰에서는 페이지 전체가 아니라 가로 메뉴 안에서만 활성 항목을 보이게 한다. */
    function reveal(container, item) {
        if (!item) return;
        const diff = item.getBoundingClientRect().right - container.getBoundingClientRect().right;
        if (diff > 0) container.scrollLeft += diff + 10;
    }

    /** 전표·등록 양식의 수정만 보호한다. 목록 검색, 인쇄 선택과 자동 스캔 분기는 방해하지 않는다. */
    function markEdited(field) {
        const form = field.form;
        if (!form || form.method !== 'post' || form.hasAttribute('data-documents')) return;
        if (form.id === 'changelist-form' && !/^form-\d+-/.test(field.name)) return;
        if (field.type === 'search' || field.type === 'hidden') return;
        edited.add(form);
        leaving = false;
        strip.querySelector('.is-active')?.classList.add('is-edited');
    }

    /** 자동 초기화 이벤트는 제외하고 사용자가 직접 변경한 항목만 추적한다. */
    function track(event) {
        if (event.isTrusted) markEdited(event.target);
    }

    /** 저장 성공 후 복귀한 작업에서 입력값을 두 번 불러오지 않게 한다. */
    function submit(event) {
        const form = event.target;
        if (event.defaultPrevented || form.method !== 'post' || event.submitter?.formTarget === '_blank') return;
        if (form.id === 'logout-form' || form.querySelector('[name=logout]')) {
            if ((unsaved() || tabs.some(hasDraft)) && !window.confirm('작성 중인 입력을 지우고 로그아웃할까요?')) {
                event.preventDefault();
                return;
            }
            clearPrior();
        } else if ([...edited].some(other => other !== form)
                   && !window.confirm('다른 양식에 저장하지 않은 입력이 있습니다. 해당 입력을 버리고 계속할까요?')) {
            event.preventDefault();
            return;
        } else if (form === quote) {
            // 통신 실패나 유효성 오류를 저장 성공으로 간주하지 않는다.
            window.quoteDraft?.capture();
            try { sessionStorage.setItem(scope + ':sending', current.ref || 'new'); } catch { /* 저장소 미지원 */ }
        }
        allowOnce();
    }

    remember();
    if (quote?.dataset.restored) edited.add(quote);
    render();
    reveal(root.querySelector('.work-nav'), root.querySelector('.work-nav [aria-current]'));
    document.addEventListener('input', track);
    document.addEventListener('change', track);
    // Django 자동완성은 원래 선택 항목을 스크립트로 바꾸므로 전용 사용자 이벤트도 확인한다.
    window.django?.jQuery?.(document).on('select2:select select2:unselect select2:clear',
        'form[method=post] select', event => markEdited(event.target));
    document.addEventListener('inventory:scan-route', allowOnce);
    document.addEventListener('submit', submit);
    document.addEventListener('click', event => {
        const link = event.target.closest('a[href]');
        if (!link || link.target || link.download || link.origin !== location.origin || event.defaultPrevented
            || event.button !== 0 || event.ctrlKey || event.shiftKey || event.altKey || event.metaKey) return;
        if (link.pathname !== location.pathname || link.search !== location.search) prepare();
    });
    window.addEventListener('beforeunload', event => {
        if (leaving || !unsaved()) return;
        event.preventDefault();
        event.returnValue = true;
    });
    window.addEventListener('pageshow', event => {
        if (event.persisted) location.reload();
    });
})();
