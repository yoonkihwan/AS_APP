/* 업무 트리는 화면을 바꾸지 않고 열 수 있다. 작은 화면에서는 본문을 가리는 동안만 초점을 제한한다. */
(() => {
    const root = document.documentElement;
    const side = document.querySelector('.work-aside');
    if (!side) return;
    const open = document.querySelector('.work-open');
    const close = side.querySelector('.work-fold');
    const shade = document.querySelector('.work-shade');
    const small = matchMedia('(max-width: 960px)');
    const groups = side.querySelectorAll('.work-group-line button');
    const memory = 'workMenuFolded';

    /** 기기에는 메뉴 폭 설정만 보관한다. 사용자나 거래 정보는 기록하지 않는다. */
    function loadWidth() {
        try { return localStorage.getItem(memory) === '1'; }
        catch { return false; }
    }

    /** 즐겨찾기가 여러 개여도 선택된 메뉴 항목이 스크롤 영역 안에 있도록 한다. */
    function reveal() {
        const scroll = side.querySelector('.work-scroll');
        const item = scroll.querySelector('a[aria-current]') || scroll.querySelector('.is-current');
        if (!item) return;
        const diff = item.getBoundingClientRect().bottom - scroll.getBoundingClientRect().bottom;
        if (diff > 0) scroll.scrollTop += diff + 12;
    }

    /** 모바일은 닫힌 상태로 시작하고 데스크톱에서만 접기 상태를 유지한다. */
    function update(expanded, focus = true) {
        const mobile = small.matches;
        const overlay = mobile && expanded;
        root.toggleAttribute('data-menu-open', overlay);
        root.toggleAttribute('data-menu-folded', !mobile && !expanded);
        shade.hidden = !overlay;
        open.setAttribute('aria-expanded', String(expanded));
        close.firstElementChild.textContent = mobile ? 'close' : 'left_panel_close';
        close.title = mobile ? '업무 메뉴 닫기' : '업무 메뉴 접기';
        close.setAttribute('aria-label', close.title);
        const body = document.querySelector('#main, .work-body');
        if (body) body.inert = overlay;
        if (focus) (expanded ? close : open).focus({preventScroll: true});
        if (expanded) reveal();
    }

    /** 뷰포트가 바뀌면 남아 있던 모바일 가림막과 본문 잠금을 함께 해제한다. */
    function reset() {
        update(!small.matches && !loadWidth(), false);
    }

    /** 서랍 밖 클릭이나 닫기 버튼은 입력 폼을 건드리지 않는다. */
    function setMenu(expanded) {
        if (!small.matches) {
            try { localStorage.setItem(memory, expanded ? '0' : '1'); }
            catch { /* 저장소 없이 현재 화면에서만 적용한다. */ }
        }
        update(expanded);
    }

    groups.forEach(button => button.addEventListener('click', () => {
        button.setAttribute('aria-expanded', String(button.getAttribute('aria-expanded') !== 'true'));
    }));
    open.addEventListener('click', () => setMenu(true));
    close.addEventListener('click', () => setMenu(false));
    shade.addEventListener('click', () => setMenu(false));
    side.addEventListener('keydown', event => {
        if (shade.hidden) return;
        if (event.key === 'Escape') {
            event.preventDefault();
            setMenu(false);
        } else if (event.key === 'Tab') {
            const first = side.querySelector('.work-brand a');
            const last = side.querySelector('.logout-btn');
            if ((event.shiftKey && event.target === first) || (!event.shiftKey && event.target === last)) {
                event.preventDefault();
                (event.shiftKey ? last : first).focus();
            }
        }
    });
    /** 메뉴 자체는 유지하고 현재 업무, 선택 표시와 모바일 서랍만 갱신한다. */
    document.addEventListener('work:mounted', () => {
        const {current, active} = document.getElementById('main').dataset;
        const home = side.querySelector('.work-home');
        if (current === 'portal') home.setAttribute('aria-current', 'page');
        else home.removeAttribute('aria-current');
        for (const button of groups) {
            const group = button.closest('.work-group');
            const selected = group.dataset.areaKey === current;
            const expanded = selected || (current === 'portal' && group.dataset.areaKey === 'inventory');
            group.classList.toggle('is-current', selected);
            button.setAttribute('aria-expanded', String(expanded));
        }
        side.querySelectorAll('[data-route]').forEach(link => {
            if (link.dataset.route === active) link.setAttribute('aria-current', 'page');
            else link.removeAttribute('aria-current');
        });
        reset();
    });
    small.addEventListener('change', reset);
    reset();
})();
