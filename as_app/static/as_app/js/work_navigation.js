/* 업무 화면의 GET 이동만 처리한다. 주소 직접 열기와 등록·발행은 기존 서버 경로를 유지한다. */
const sidebar = document.querySelector('.work-aside');
const assets = document.getElementById('work-navigation').dataset.static;
const hints = document.getElementById('work-hints').content.querySelectorAll('link');
const styles = new Map([...document.styleSheets].filter(sheet => sheet.href).map(sheet => [sheet.href, true]));
const modules = new Map();
let screen = new AbortController();
let pending;
let warming;
let pressed;
let position = history.state?.workPosition ?? 0;
let displayed = location.href;

/** 템플릿이 선언한 같은 출처의 정적 모듈과 스타일만 사용한다. */
function assetURL(link) {
    const url = new URL(link.getAttribute('href'), location.origin);
    if (url.origin !== location.origin || !url.pathname.startsWith(assets)) throw new Error('잘못된 정적 파일');
    return url;
}

/** 화면에 종속된 스타일은 해당 업무 선택자 아래에만 적용한다. 한 번 받은 파일은 다시 삽입하지 않는다. */
function loadStyle(url) {
    if (!styles.has(url.href)) {
        const node = document.createElement('link');
        node.rel = 'stylesheet';
        node.href = url.href;
        styles.set(url.href, new Promise((resolve, reject) => {
            node.onload = () => resolve(true);
            node.onerror = () => {
                styles.delete(url.href);
                node.remove();
                reject(new Error('스타일을 읽지 못했습니다.'));
            };
        }));
        document.head.append(node);
    }
    return styles.get(url.href);
}

/** 모듈은 미리 받을 수 있지만 화면별 이벤트 등록은 본문을 바꾼 뒤 한 번만 실행한다. */
function loadModule(url) {
    if (!modules.has(url.href)) modules.set(url.href, import(url.href));
    return modules.get(url.href);
}

/** 등록 화면, 첨부 파일, 인쇄본, 새 창, 수정 키 클릭은 브라우저에 맡긴다. */
function destination(link) {
    if (!link || link.target || link.hasAttribute('download') || link.origin !== location.origin) return false;
    if (link.hash && link.pathname === location.pathname && link.search === location.search) return false;
    return workPath(link.pathname);
}

/** 같은 출처의 링크와 검색 양식이 공유하는 화면 경로다. */
function workPath(path) {
    return ['/', '/inventory/', '/admin/', '/admin/as_app/estimateticket/documents/'].includes(path)
        || (path.startsWith('/delivery/') && path.endsWith('/') && !/\/(download|archive|quotes\/items|preview)\/$/.test(path));
}

/** 자주 쓰는 화면의 공통 파일을 포인터 또는 키보드 선택 시 준비한다. 개인 HTML은 미리 요청하지 않는다. */
function warm(event) {
    clearTimeout(warming);
    const link = event.target.closest('a[href]');
    if (!destination(link) || navigator.connection?.saveData) return;
    warming = setTimeout(() => {
        const path = link.pathname;
        const areas = [path.split('/')[1] || 'portal'];
        if (path.includes('/closing/')) areas.push('closing');
        if (path.includes('/documents/')) areas.push(path.includes('/orders/') ? 'orders' : 'issues');
        if (path.endsWith('/quotes/new/') || path.endsWith('/edit/')) areas.push('quote');
        if (/^\/delivery\/(companies|prices|items)\//.test(path)) areas.push('catalog');
        for (const link of hints) {
            if (!link.dataset.area.split(' ').some(area => areas.includes(area))) continue;
            const url = assetURL(link);
            if (url.pathname.endsWith('.js')) loadModule(url).catch(() => {});
            else Promise.resolve(loadStyle(url)).catch(() => {});
        }
    }, 70);
}

/** 본문에서 참조한 파일을 병렬로 받고 초기화 순서는 서버가 지정한 대로 유지한다. */
async function prepare(resources) {
    return Promise.all([...resources.querySelectorAll('link[rel=stylesheet],link[data-work-module]')]
        .map(link => link.rel === 'stylesheet' ? loadStyle(assetURL(link)) : loadModule(assetURL(link))));
}

/** 페이지 단위 전역 이벤트와 진행 중인 바코드 조회 등은 이전 화면과 함께 정리한다. */
function mount(scripts) {
    for (const script of scripts) script?.default?.(screen.signal);
    document.dispatchEvent(new Event('work:mounted'));
}

/** 뒤늦은 응답이 다시 선택한 메뉴나 새 입력을 덮지 않게 한다. */
function cancel() {
    if (!pending) return;
    pending.abort();
    pending.link?.removeAttribute('data-loading');
    document.documentElement.removeAttribute('data-work-busy');
    document.getElementById('main').removeAttribute('aria-busy');
    pending = null;
}

// 업무 HTML은 저장하지 않는다. 같은 메뉴의 누르기와 클릭 사이에만 한 요청을 이어 쓴다.
function requestPage(url) {
    const task = new AbortController();
    task.response = fetch(url, {
        mode: 'same-origin', cache: 'no-store', redirect: 'error', signal: task.signal,
        headers: {'X-Work-View': sidebar.dataset.guard},
    }).catch(() => null);
    return task;
}

/** 드래그·길게 누르기·클릭 취소 시 이전 응답을 재사용하지 않는다. */
function discardPress() {
    if (!pressed) return;
    clearTimeout(pressed.timer);
    if (pressed !== pending) pressed.abort();
    pressed = null;
}

/** 사용자가 왼쪽 메뉴를 실제로 누른 순간에만 서버 조회를 시작한다. */
function press(event) {
    discardPress();
    if (!event.isPrimary || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest('.work-aside a[href]');
    if (!destination(link) || !window.workGuard?.canPress()) return;
    pressed = requestPage(new URL(link.href));
    pressed.link = link;
    pressed.url = link.href;
    pressed.timer = setTimeout(discardPress, 350);
}

/** 클릭마다 현재 권한으로 본문을 조회하고 세션·권한 변경 및 통신 오류 시 일반 페이지로 복귀한다. */
async function visit(url, link, back = false) {
    cancel();
    const task = pending = pressed?.link === link && pressed?.url === url.href ? pressed : requestPage(url);
    discardPress();
    task.link = link;
    const old = document.getElementById('main');
    link?.setAttribute('data-loading', '');
    old.setAttribute('aria-busy', 'true');
    document.documentElement.setAttribute('data-work-busy', '');
    const timeout = setTimeout(() => task.abort(), 10000);
    try {
        const response = await task.response;
        if (!response?.ok || !response.headers.get('Content-Type')?.startsWith('text/html')) {
            throw new Error('본문 조회 실패');
        }
        const buffer = document.createElement('template');
        buffer.innerHTML = await response.text();
        const main = buffer.content.querySelector('main[data-screen]');
        const resources = buffer.content.getElementById('work-resources');
        const pins = buffer.content.getElementById('work-pins');
        if (!resources || !pins || main?.dataset.guard !== sidebar.dataset.guard) throw new Error('전체 화면 필요');
        const scripts = await prepare(resources.content);
        if (task !== pending) return;
        if (!back) history.pushState({workPosition: ++position}, '', url);
        displayed = url.href;
        screen.abort();
        screen = new AbortController();
        sidebar.dataset.page = main.dataset.screen;
        sidebar.dataset.results = '';
        const list = sidebar.querySelector('[data-pins]');
        list.replaceChildren(pins.content);
        sidebar.querySelector('[data-no-pins]').hidden = Boolean(list.children.length);
        document.title = main.dataset.title;
        old.replaceWith(main);
        mount(scripts);
        main.focus({preventScroll: true});
        const anchor = url.hash && document.getElementById(decodeURIComponent(url.hash.slice(1)));
        if (anchor) anchor.scrollIntoView();
        else window.scrollTo(0, 0);
    } catch {
        if (task !== pending) return;
        if (back || displayed === url.href) location.replace(url);
        else location.assign(url);
    } finally {
        clearTimeout(timeout);
        if (task === pending) cancel();
    }
}

/** 저장 전 변경이 남은 경우에는 기존 beforeunload 검사를 사용한다. */
function follow(event) {
    if (event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const link = event.target.closest('a[href]');
    if (!link) return;
    if (!destination(link) || !window.workGuard?.canSwitch()) {
        if (location.href === displayed) cancel();
        discardPress();
        return;
    }
    event.preventDefault();
    visit(new URL(link.href), link);
}

/** 조회용 필터만 부분 전환한다. 저장·PDF·파일 내려받기 폼은 브라우저가 제출한다. */
function filter(event) {
    const form = event.target;
    if (event.defaultPrevented || !form.matches('.delivery form:is(.d-filters,[data-work-filter])[method=get]') ||
        form.target || event.submitter?.hasAttribute('formaction') || !window.workGuard?.canSwitch()) return;
    const url = new URL(form.action);
    if (url.origin !== location.origin || !workPath(url.pathname)) return;
    event.preventDefault();
    url.search = new URLSearchParams(new FormData(form, event.submitter)).toString();
    visit(url, null);
}

/** 이전 기록에는 주소와 순번만 남긴다. 거래 데이터는 뒤로 갈 때도 서버에서 다시 조회한다. */
function restore(event) {
    cancel();
    const target = event.state?.workPosition;
    // 이력 이동은 주소가 먼저 바뀐다. 새 본문이 오기 전에 기존 양식이 다른 주소에 제출되지 않게 한다.
    const main = document.getElementById('main');
    const samePage = location.href.split('#')[0] === displayed.split('#')[0];
    main.inert = !samePage || document.documentElement.hasAttribute('data-menu-open');
    if (samePage && location.hash !== new URL(displayed).hash) {
        displayed = location.href;
        return;
    }
    if (location.href === displayed && target === position) return;
    if (!window.workGuard.canSwitch() && !confirm('저장하지 않은 입력을 버리고 이동할까요?')) {
        if (Number.isInteger(target) && position !== target) history.go(position - target);
        else {
            history.replaceState({workPosition: position}, '', displayed);
            main.inert = document.documentElement.hasAttribute('data-menu-open');
        }
        return;
    }
    position = target ?? position;
    visit(new URL(location.href), null, true);
}

/** 최초 진입도 부분 이동과 같은 초기화 순서를 쓴다. */
async function start() {
    const scripts = await Promise.all([...document.head.querySelectorAll('link[data-work-module]')]
        .map(link => loadModule(assetURL(link))));
    mount(scripts);
    history.replaceState({workPosition: position}, '', location.href);
    document.addEventListener('pointerover', warm);
    document.addEventListener('focusin', warm);
    document.addEventListener('pointerdown', press);
    document.addEventListener('pointercancel', discardPress);
    document.addEventListener('visibilitychange', discardPress);
    document.addEventListener('click', follow);
    document.addEventListener('submit', filter);
    for (const type of ['submit', 'input', 'change']) {
        document.addEventListener(type, event => {
            if (location.href.split('#')[0] !== displayed.split('#')[0] && event.target.closest('#main')) {
                event.preventDefault();
                event.stopImmediatePropagation();
                return;
            }
            discardPress();
            cancel();
        }, true);
    }
    window.addEventListener('popstate', restore);
    window.addEventListener('pagehide', cancel);
}
start().catch(() => {
    // 초기 파일 수신 실패 시 기본 링크를 살리고 자동 새로 고침으로 작성 중인 입력을 지우지 않는다.
    const notice = document.createElement('div');
    notice.className = 'work-notice error';
    notice.setAttribute('role', 'alert');
    notice.textContent = '화면을 준비하지 못했습니다. 입력한 내용을 확인한 뒤 새로 고침해 주세요.';
    document.getElementById('main').prepend(notice);
});
