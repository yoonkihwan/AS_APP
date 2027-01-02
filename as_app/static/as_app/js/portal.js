/* 입력한 요청을 지우지 않고 작성 영역만 접거나 펼친다. */
export default function mount(signal) {
    const toggle = document.getElementById('board-toggle');
    const panel = document.getElementById('board-panel');
    if (!toggle || !panel) return;
    toggle.addEventListener('click', () => {
        const open = panel.hidden;
        panel.hidden = !open;
        panel.classList.toggle('open', open);
        toggle.setAttribute('aria-expanded', String(open));
        toggle.querySelector('[data-board-title]').textContent = open ? '접기' : '요청 작성';
        toggle.querySelector('.material-symbols-outlined').textContent = open ? 'expand_less' : 'add';
        if (open) panel.querySelector('input[name="improvement_title"]').focus();
    });
}

// 미승인·일반 계정은 업무 메뉴 없이 게시판만 연다.
if (!document.querySelector(".work-aside")) mount();
