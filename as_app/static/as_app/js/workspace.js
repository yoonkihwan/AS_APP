/* 업무를 바꿀 때 작성 중인 견적만 보관하고 나머지 등록 양식은 이탈 전에 확인한다. */
(() => {
    const root = document.querySelector('[data-workspace]');
    const scope = root?.dataset.workspace;
    let quote;
    let page;
    const edited = new Set();
    let leaving = false;

    /** 로그아웃·권한 회수 시 입력을 지우고 같은 로그인에서는 납품 견적만 이어 쓴다. */
    function cleanStorage(keep) {
        const results = (root?.dataset.results || '').split(' ');
        try {
            for (const key of Object.keys(sessionStorage)) {
                if (!key.startsWith('as-work:')) continue;
                if (keep && key.startsWith(keep + ':quote:')) continue;
                if (keep && key.startsWith(keep + ':sending:')) {
                    // 전송한 화면에서 저장 성공을 확인한 견적만 비운다. 오류 시에는 입력을 남긴다.
                    const ref = key.slice((keep + ':sending:').length);
                    if (results.includes('saved-quote-' + ref)) {
                        sessionStorage.removeItem(keep + ':quote:' + sessionStorage.getItem(key));
                    }
                }
                sessionStorage.removeItem(key);
            }
        } catch { /* 저장소가 차단돼도 기존 메뉴와 이탈 경고는 동작한다. */ }
    }

    /** 다른 업무에서 로그아웃할 때도 작성 중인 견적이 있으면 한 번 더 확인한다. */
    function hasDraft() {
        try { return scope && Object.keys(sessionStorage).some(key => key.startsWith(scope + ':quote:')); }
        catch { return false; }
    }

    /** 새 페이지가 로드되지 않으면 이탈 방지 기능을 다시 적용한다. */
    function allowOnce() {
        leaving = true;
        setTimeout(() => { leaving = false; }, 1500);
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

    /** 전표·등록 양식의 수정만 보호한다. 목록 검색, 인쇄 선택과 자동 스캔 분기는 방해하지 않는다. */
    function markEdited(field) {
        const form = field.form;
        if (!form || form.method !== 'post' || form.hasAttribute('data-documents')) return;
        if (form.id === 'changelist-form' && !/^form-\d+-/.test(field.name)) return;
        if (field.type === 'search' || field.type === 'hidden') return;
        edited.add(form);
        leaving = false;
    }

    /** 자동 초기화 이벤트는 제외하고 사용자가 직접 변경한 항목만 추적한다. */
    function track(event) {
        if (event.isTrusted) markEdited(event.target);
    }

    /** 다른 양식의 미저장 내용을 먼저 보호하고 제출한 견적의 저장 확인을 준비한다. */
    function submit(event) {
        const form = event.target;
        if (event.defaultPrevented || form.method !== 'post' || event.submitter?.formTarget === '_blank') return;
        if (form.id === 'logout-form' || form.querySelector('[name=logout]')) {
            if ((unsaved() || hasDraft()) && !window.confirm('작성 중인 입력을 지우고 로그아웃할까요?')) {
                event.preventDefault();
                return;
            }
            cleanStorage();
        } else if ([...edited].some(other => other !== form)
                   && !window.confirm('다른 양식에 저장하지 않은 입력이 있습니다. 해당 입력을 버리고 계속할까요?')) {
            event.preventDefault();
            return;
        } else if (form === quote) {
            // 통신 실패나 유효성 오류를 저장 성공으로 간주하지 않는다.
            window.quoteDraft?.capture();
            try { sessionStorage.setItem(scope + ':sending:' + quote.dataset.quoteRef, location.pathname); }
            catch { /* 저장소 미지원 */ }
        }
        allowOnce();
    }

    cleanStorage(scope);
    if (!root) return;
    /** 본문이 바뀔 때만 이전 양식 참조를 해제하고 새 견적의 복원 상태를 확인한다. */
    function bindForm() {
        // 첫 모듈을 기다리던 중 사용자가 먼저 입력한 값도 보호한다.
        for (const form of edited) if (!form.isConnected) edited.delete(form);
        leaving = false;
        page = root.dataset.page;
        quote = document.querySelector('#sales-form[data-quote]');
        if (quote?.dataset.restored) edited.add(quote);
        quote?.querySelector('[data-discard-quote]')?.addEventListener('click', () => {
            if (!window.quoteDraft?.discard()) return;
            allowOnce();
            location.replace(location.pathname + location.search);
        });
    }

    /** 다른 양식은 브라우저의 이탈 확인을 거치고 보관이 끝난 견적만 즉시 전환한다. */
    function canSwitch() {
        return !unsaved() || (edited.size === 1 && edited.has(quote) && window.quoteDraft?.capture());
    }

    if (!document.getElementById('work-navigation')) bindForm();
    document.addEventListener('work:mounted', () => {
        cleanStorage(scope);
        bindForm();
    });
    window.workGuard = {canSwitch, canPress: () => !unsaved()};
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
        if (link.pathname === location.pathname && link.search === location.search && link.hash) return;
        if (edited.size === 1 && edited.has(quote) && window.quoteDraft?.capture()) allowOnce();
    });
    window.addEventListener('beforeunload', event => {
        if (leaving || !unsaved()) return;
        event.preventDefault();
        event.returnValue = true;
    });
    window.addEventListener('pageshow', event => {
        // 뒤로 가기에서 캐시가 이전 로그인 화면을 복원해도 POST 재전송 없이 권한을 다시 확인한다.
        if (!event.persisted) return;
        allowOnce();
        location.replace(location.pathname + location.search);
    });
})();
