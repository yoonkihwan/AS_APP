// ── 기간별 입출고 이력 날짜 자동 설정 (이번 달) ──
export default function mount() {
    const now = new Date();
    const y = now.getFullYear();
    const m = String(now.getMonth() + 1).padStart(2, '0');
    const lastDay = new Date(y, now.getMonth() + 1, 0).getDate();
    const startEl = document.getElementById('history-start');
    const endEl = document.getElementById('history-end');
    if (startEl) startEl.value = `${y}-${m}-01`;
    if (endEl) endEl.value = `${y}-${m}-${String(lastDay).padStart(2, '0')}`;

    // 할 일 영역의 이벤트는 현재 본문의 요소에만 등록한다.
    const todoList = document.getElementById('todo-list');
    const todoInput = document.getElementById('todo-input');
    const addBtn = document.getElementById('todo-add-btn');
    const csrfToken = document.getElementById('todo-panel').dataset.csrfToken;

    const API_BASE = '/inventory/tool_inventory/todoitem/api';

    // 첫 항목이 생기면 빈 목록 안내를 제거한다.
    function removeEmptyMsg() {
        const emptyEl = document.getElementById('todo-empty');
        if (emptyEl) emptyEl.remove();
    }

    // 새 할 일의 제목은 서버에서 온 일반 텍스트로 표시한다.
    function createTodoElement(id, title, isDone) {
        const li = document.createElement('li');
        li.className = 'todo-item';
        li.dataset.id = id;

        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.className = 'todo-checkbox';
        cb.checked = isDone;
        cb.setAttribute('aria-label', title + ' 완료');

        const span = document.createElement('span');
        span.className = 'todo-text' + (isDone ? ' done' : '');
        span.textContent = title;

        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'todo-delete';
        delBtn.title = '삭제';
        delBtn.setAttribute('aria-label', title + ' 삭제');
        delBtn.innerHTML = '<span class="material-symbols-outlined" aria-hidden="true">close</span>';

        li.appendChild(cb);
        li.appendChild(span);
        li.appendChild(delBtn);
        return li;
    }

    // 서버가 저장한 할 일만 완료 항목 앞에 끼워 넣는다.
    function addTodo() {
        const title = todoInput.value.trim();
        if (!title) return;
        todoInput.value = '';

        fetch(API_BASE + '/add/', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-CSRFToken': csrfToken,
            },
            body: JSON.stringify({ title: title }),
        })
            .then(r => r.json())
            .then(data => {
                if (data.ok) {
                    removeEmptyMsg();
                    const el = createTodoElement(data.id, data.title, false);
                    // 미완료 항목은 상단에 추가
                    const firstDone = todoList.querySelector('.todo-item input[type=checkbox]:checked');
                    if (firstDone) {
                        todoList.insertBefore(el, firstDone.closest('.todo-item'));
                    } else {
                        todoList.appendChild(el);
                    }
                }
            })
            .catch(err => console.error('할 일 추가 오류:', err));
    }

    addBtn.addEventListener('click', addTodo);
    // 할 일 입력 중에는 엔터를 스캔 완료로 처리하지 않는다.
    todoInput.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') {
            e.preventDefault();
            addTodo();
        }
    });

    // 이벤트 위임: 토글 + 삭제
    todoList.addEventListener('change', function (e) {
        if (!e.target.matches('.todo-checkbox')) return;
        const item = e.target.closest('.todo-item');
        const id = item.dataset.id;
        const isDone = e.target.checked;

        item.querySelector('.todo-text').classList.toggle('done', isDone);

        fetch(API_BASE + '/toggle/' + id + '/', {
            method: 'POST',
            headers: { 'X-CSRFToken': csrfToken },
        }).catch(err => console.error('상태 변경 오류:', err));
    });

    // 삭제가 성공한 뒤 목록에서 지우고 실패 시 원래 상태로 복구한다.
    todoList.addEventListener('click', function (e) {
        const delBtn = e.target.closest('.todo-delete');
        if (!delBtn) return;
        const item = delBtn.closest('.todo-item');
        const id = item.dataset.id;
        item.style.opacity = '0.3';

        fetch(API_BASE + '/delete/' + id + '/', {
            method: 'POST',
            headers: { 'X-CSRFToken': csrfToken },
        })
            .then(r => r.json())
            .then(data => {
                if (data.ok) item.remove();
                else item.style.opacity = '1';
            })
            .catch(() => { item.style.opacity = '1'; });
    });
}
