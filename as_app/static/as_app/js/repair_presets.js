// 견적등록과 수리기록에서 수리 세트별 부품·공임을 같은 규칙으로 선택한다.
document.addEventListener('DOMContentLoaded', function() {
    const presets = JSON.parse(document.getElementById('repair-presets').textContent);
    const partsMeta = JSON.parse(document.getElementById('parts-meta').textContent);
    if (!presets.length) return;

    // 부품 메타 정보 맵 생성 (id -> {part_type, price})
    const metaMap = {};
    partsMeta.forEach(function(p) {
        metaMap[p.id] = { part_type: p.part_type, price: p.price };
    });

    // 부품 테이블 위젯 영역 찾기
    const widget = document.querySelector('.parts-table-widget');
    if (!widget) return;

    // 활성 상태 추적
    const activePresets = new Set();

    // ── 프리셋 컨테이너 생성 ──
    const container = document.createElement('div');
    container.id = 'preset-container';

    // 작업 제목
    const header = document.createElement('div');
    header.innerHTML = '<div>수리 세트 빠른 적용 <span>(여러 개 선택 가능 · 공임은 최고가 자동 선택)</span></div>';

    // 초기화 버튼을 헤더 우측으로 배치
    const resetBtn = document.createElement('button');
    resetBtn.type = 'button';
    resetBtn.textContent = '✕ 전체 해제';
    header.appendChild(resetBtn);
    container.appendChild(header);

    // ── 행 스타일 동기화 함수 ──
    function syncRowStyles() {
        widget.querySelectorAll('.parts-row').forEach(function(row) {
            const cb = row.querySelector('input[type="checkbox"]');
            if (cb) {
                if (cb.disabled) cb.checked = false;
                row.classList.toggle('selected-row', cb.checked);
            }
        });
        widget.dispatchEvent(new Event('change'));
    }

    // ── 세트 적용 로직 ──
    function applyActivePresets() {
        // 모든 체크박스 해제
        const checkboxes = widget.querySelectorAll('input[type="checkbox"]');
        checkboxes.forEach(function(cb) { cb.checked = false; });

        if (activePresets.size === 0) {
            syncRowStyles();
            return;
        }

        // 활성 세트들의 부품/공임 수집
        const allPartIds = new Set();
        const laborCandidates = []; // {id, price}

        activePresets.forEach(function(presetId) {
            const preset = presets.find(function(p) { return p.id === presetId; });
            if (!preset) return;

            // 부품 추가
            preset.part_ids.forEach(function(id) { allPartIds.add(id); });

            // 공임 후보 수집
            preset.labor_ids.forEach(function(id) {
                const meta = metaMap[id];
                if (meta && meta.price !== null) {
                    laborCandidates.push({ id: id, price: meta.price });
                }
            });
        });

        // 부품 체크
        allPartIds.forEach(function(id) {
            const cb = widget.querySelector('input[type=checkbox][value="' + id + '"]');
            if (cb) cb.checked = true;
        });

        // 공임: 최고가 1개만 선택
        if (laborCandidates.length > 0) {
            laborCandidates.sort(function(a, b) { return b.price - a.price; });
            const highestLabor = laborCandidates[0];
            const cb = widget.querySelector('input[type=checkbox][value="' + highestLabor.id + '"]');
            if (cb) cb.checked = true;
        }

        syncRowStyles();
    }

    // ── 테이블 영역 생성 ──
    const presetTable = document.createElement('table');
    const tHead = document.createElement('thead');
    tHead.innerHTML = '<tr><th>선택</th><th>수리 세트명</th><th>합계 금액</th></tr>';
    presetTable.appendChild(tHead);

    const tBody = document.createElement('tbody');
    presetTable.appendChild(tBody);

    // ── 세트 행 일괄 렌더링 ──
    presets.forEach(function(preset) {
        const tr = document.createElement('tr');
        const tdCheck = document.createElement('td');
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.dataset.presetId = preset.id;
        checkbox.setAttribute('aria-label', preset.name);
        tdCheck.appendChild(checkbox);

        const tdName = document.createElement('td');
        tdName.textContent = preset.name;

        const tdPrice = document.createElement('td');
        tdPrice.textContent = preset.total_price.toLocaleString() + '원';

        tr.appendChild(tdCheck);
        tr.appendChild(tdName);
        tr.appendChild(tdPrice);

        // 클릭으로 토글
        tr.addEventListener('click', function(e) {
            // 체크박스 자체를 눌렀을 때는 브라우저가 이미 선택을 반전했다.
            if (e.target !== checkbox) checkbox.checked = !checkbox.checked;

            if (checkbox.checked) {
                activePresets.add(preset.id);
            } else {
                activePresets.delete(preset.id);
            }
            applyActivePresets();
        });

        tBody.appendChild(tr);
    });

    // "초기화" 버튼 동작
    resetBtn.addEventListener('click', function() {
        activePresets.clear();
        tBody.querySelectorAll('tr').forEach(tr => {
            const cb = tr.querySelector('input[type="checkbox"]');
            if (cb) cb.checked = false;
        });
        const widgetCheckboxes = widget.querySelectorAll('input[type="checkbox"]');
        widgetCheckboxes.forEach(function(cb) { cb.checked = false; });
        syncRowStyles();
    });

    container.appendChild(presetTable);

    // 위젯 앞에 삽입
    widget.parentNode.insertBefore(container, widget);
});
