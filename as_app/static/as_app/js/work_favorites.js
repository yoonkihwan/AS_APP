/* 화면 제목 옆의 별표로 이 계정의 메뉴를 추가하거나 해제한다. */
(() => {
    const root = document.querySelector('.work-head');
    if (!root) return;
    const menu = root.querySelector('.work-stars');
    const button = document.querySelector('[data-pin]');
    const status = document.querySelector('.work-message');
    const list = menu.querySelector('[data-pins]');
    let timer;

    // 목록 밖을 누르거나 Escape를 입력하면 메뉴를 닫는다. 스캐너의 키는 가로채지 않는다.
    document.addEventListener('click', event => {
        if (!menu.contains(event.target)) menu.open = false;
    });
    menu.addEventListener('keydown', event => {
        if (event.key === 'Escape' && menu.open) {
            menu.open = false;
            menu.querySelector('summary').focus();
        }
    });
    if (!button) return;
    const route = root.dataset.page;
    const page = JSON.parse(document.getElementById('work-pages').textContent)[route];

    /** 서버 저장이 끝난 후에만 현재 화면과 목록의 표시를 함께 변경한다. */
    function reflect(pinned) {
        button.setAttribute('aria-pressed', String(pinned));
        const link = [...list.children].find(row => row.getAttribute('href') === page.url);
        if (pinned && !link) {
            const entry = document.createElement('a');
            const area = document.createElement('small');
            area.textContent = page.area;
            entry.href = page.url;
            entry.append(area, page.label);
            list.append(entry);
        } else if (!pinned) link?.remove();
        menu.querySelector('[data-no-pins]').hidden = Boolean(list.children.length);
    }

    /** 중복 클릭을 막고 세션 만료나 권한 회수 시 저장한 것으로 표시하지 않는다. */
    async function toggle() {
        const pinned = button.getAttribute('aria-pressed') !== 'true';
        button.disabled = true;
        window.clearTimeout(timer);
        try {
            const response = await fetch(button.dataset.pin, {
                method: 'POST', mode: 'same-origin', redirect: 'error',
                headers: {'X-CSRFToken': button.dataset.csrf},
                body: new URLSearchParams({route, pinned: pinned ? '1' : '0'}),
            });
            if (!response.ok) throw new Error();
            const result = await response.json();
            if (result.route !== route || result.pinned !== pinned) throw new Error();
            reflect(pinned);
            status.textContent = pinned ? '즐겨찾기에 추가했습니다.' : '즐겨찾기에서 삭제했습니다.';
            status.classList.remove('error');
        } catch {
            status.textContent = '저장하지 못했습니다. 로그인과 권한을 확인하세요.';
            status.classList.add('error');
        } finally {
            button.disabled = false;
            status.hidden = false;
            timer = window.setTimeout(() => { status.hidden = true; }, 4500);
        }
    }
    button.addEventListener('click', toggle);
})();
