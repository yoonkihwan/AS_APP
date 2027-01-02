/* PDF 확인 중에는 작성 화면을 유지한다. 대화상자가 없는 환경은 원래 새 탭 동작을 사용한다. */
export default function mount(signal) {
    const dialog = document.querySelector('#sales-preview');
    const open = document.querySelector('[data-document-preview]');
    if (!dialog?.showModal || !open) return;
    const form = open.closest('form');
    const issue = form.querySelector('[data-issue]');
    const confirm = dialog.querySelector('[data-confirm]');
    const frame = dialog.querySelector('iframe');
    const link = dialog.querySelector('a');
    const status = dialog.querySelector('[data-status]');
    let task;
    let file;

    /** 서버에서 현재 작성값을 검증한 PDF만 표시한다. 오류 응답은 문서로 열지 않는다. */
    async function preview(event) {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        if (!form.reportValidity()) return;
        const request = task = new AbortController();
        const options = {signal: request.signal};
        if (open.formAction) {
            options.method = 'POST';
            options.body = new FormData(form);
        }
        status.classList.remove('error');
        status.textContent = 'PDF를 준비하고 있습니다.';
        status.hidden = false;
        dialog.showModal();
        try {
            const response = await fetch(open.formAction || open.href, options);
            const type = response.headers.get('Content-Type') || '';
            if (response.redirected || !response.ok || type !== 'application/pdf') {
                const detail = type.startsWith('text/plain') ? await response.text() : '';
                throw new Error(detail || '문서를 열 수 없습니다. 로그인 상태와 최신 내용을 확인하세요.');
            }
            const bytes = await response.blob();
            if (request.signal.aborted) return;
            file = URL.createObjectURL(bytes);
            frame.src = link.href = file;
            frame.hidden = link.hidden = confirm.disabled = false;
            status.hidden = true;
        } catch (error) {
            if (request.signal.aborted) return;
            status.classList.add('error');
            status.textContent = error instanceof TypeError ? '연결을 확인한 뒤 다시 시도하세요.' : error.message;
        }
    }

    /** 닫은 뒤 도착한 응답이 다음 미리보기를 덮지 않게 하고 임시 PDF를 해제한다. */
    function release() {
        task?.abort();
        frame.hidden = link.hidden = confirm.disabled = true;
        frame.removeAttribute('src');
        link.removeAttribute('href');
        if (file) URL.revokeObjectURL(file);
        file = null;
    }

    signal.addEventListener('abort', release, {once: true});
    open.addEventListener('click', preview);
    dialog.querySelector('[data-close]').addEventListener('click', () => dialog.close());
    dialog.addEventListener('close', release);
    // 미리보기 검증 후에도 원래 발행 버튼과 같은 요청으로 저장 직전 재검증을 한다.
    confirm.addEventListener('click', () => {
        dialog.close();
        form.requestSubmit(issue);
    });
}
