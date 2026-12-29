// 테마 토글
document.addEventListener('DOMContentLoaded', () => {
    const toggleBtn = document.getElementById('theme-toggle');
    const iconDark = document.getElementById('theme-icon-dark');
    const iconLight = document.getElementById('theme-icon-light');
    const html = document.documentElement;
    // 현재 테마에 맞는 전환 아이콘만 표시한다.
    function updateIcons() {
        if (html.classList.contains('dark')) { iconDark.style.display = 'block'; iconLight.style.display = 'none'; }
        else { iconDark.style.display = 'none'; iconLight.style.display = 'block'; }
    }
    updateIcons();
    // 다음 방문과 관리 화면에도 같은 테마를 적용한다.
    toggleBtn.addEventListener('click', () => {
        if (html.classList.contains('dark')) { html.classList.remove('dark'); localStorage.setItem('adminTheme', JSON.stringify('light')); }
        else { html.classList.add('dark'); localStorage.setItem('adminTheme', JSON.stringify('dark')); }
        updateIcons();
    });
});

// 게시판 아코디언 토글
function toggleBoard() {
    const card = document.getElementById('board-toggle');
    const panel = document.getElementById('board-panel');
    card.classList.toggle('open');
    panel.classList.toggle('open');
}
