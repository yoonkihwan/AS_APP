// ── 대시보드 전역 바코드 자동 라우팅 (스캐너 입력 시 현재 탭에서 즉시 입고/출고 폼 직행) ──
export default function mount(signal) {
    let scanBuffer = [];
    let lastKeyTime = 0;
    const SCAN_INTERVAL = 50;

    window.addEventListener("keydown", function (e) {
        const activeEl = document.activeElement;
        if (activeEl && activeEl.id === 'todo-input') {
            return; // 투두리스트 직접 타이핑 시에는 제외
        }

        const now = performance.now();
        const gap = now - lastKeyTime;
        lastKeyTime = now;

        if (e.key === "Enter") {
            if (scanBuffer.length >= 3) {
                const raw = scanBuffer.join("").trim();
                scanBuffer = [];
                const code = InventoryScanner.convertHangulToEnglish(raw).toUpperCase().trim();
                if (!code) return;

                e.preventDefault();
                e.stopPropagation();

                // 1) 툴 마스터 바코드인 경우 -> [입고 등록]으로 직행하여 툴 자동 선택
                const norm = code.replace(/[;_\-]/g, ':');
                if (norm.startsWith("TOOL:") || norm.startsWith("OOL:")) {
                    window.location.href = `/inventory/tool_inventory/inventorybatch/add/?initial_master=` + encodeURIComponent(code);
                    return;
                }

                // 2) 일반 시리얼 번호인 경우 -> API로 재고 유무 판별 후 즉시 이동!
                fetch(`/inventory/barcode-api/lookup/?serial=${encodeURIComponent(code)}`, {signal})
                    .then(r => r.json())
                    .then(data => {
                        if (signal.aborted) return;
                        if (data.is_tool_model && data.brand_id && data.tool_id) {
                            window.location.href = `/inventory/tool_inventory/inventorybatch/add/?initial_master=TOOL-${data.brand_id}-${data.tool_id}`;
                        } else if (data.found && data.is_stock) {
                            // 현재 재고 상태 -> 바로 [출고 등록]으로 이동!
                            window.location.href = `/inventory/tool_inventory/outboundbatch/add/?serial=${encodeURIComponent(code)}`;
                        } else {
                            // 미등록 신규 상태 -> 바로 [입고 등록]으로 이동!
                            window.location.href = `/inventory/tool_inventory/inventorybatch/add/?serial=${encodeURIComponent(code)}`;
                        }
                    })
                    // 조회가 지연되거나 실패하면 입고 화면에서 다시 분기한다.
                    .catch(() => {
                        if (signal.aborted) return;
                        window.location.href = `/inventory/tool_inventory/inventorybatch/add/?serial=${encodeURIComponent(code)}`;
                    });
            } else {
                scanBuffer = [];
            }
        } else if (e.key.length === 1) {
            if (gap <= SCAN_INTERVAL || scanBuffer.length === 0) {
                scanBuffer.push(e.key);
            } else {
                scanBuffer = [e.key];
            }
        }
    }, {signal});
}
