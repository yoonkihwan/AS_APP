// 첫 화면을 그리기 전에 관리 화면의 저장된 테마를 적용한다.
(function () {
    var raw = localStorage.getItem('adminTheme');
    var theme = 'auto';
    if (raw) {
        // 이전 버전에서 저장한 문자열도 읽는다.
        try {
            theme = JSON.parse(raw);
        } catch (e) {
            theme = raw;
        }
    }
    if (theme === 'dark') {
        document.documentElement.classList.add('dark');
    } else if (theme === 'light') {
        document.documentElement.classList.remove('dark');
    } else {
        if (window.matchMedia('(prefers-color-scheme: dark)').matches) {
            document.documentElement.classList.add('dark');
        } else {
            document.documentElement.classList.remove('dark');
        }
    }
})();
