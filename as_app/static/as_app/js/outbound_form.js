// 출고 등록에서 시리얼을 스캔한 순서대로 품목 행과 수량을 반영한다.
document.addEventListener("DOMContentLoaded", function () {
  const { convertHangulToEnglish } = InventoryScanner;
  const { playBeep, showToast } = InventoryScanner.createFeedback("outbound-barcode-toast", "#0b4679", 0.1);
  const { updateToolOptions, updateInventoryOptions, updateQuantityLogic, getActiveTicketRows }
    = InventoryScanner.outboundRows(playBeep);

  // 입고와 달리 품목 코드만으로는 출고할 실물을 특정할 수 없다.
  function isMasterBarcode(str) {
    const norm = str.replace(/[;_\-]/g, ':').toUpperCase();
    return /^(?:T?O?O?L)?:?\d+:\d+$/.test(norm) || norm.startsWith("TOOL:") || norm.startsWith("OOL:");
  }

  // ── 바코드 스캔 처리 핵심 함수 (다중 품목 자동 행 추가 지원) ──
  function handleScannedSerial(rawSerial) {
    const serial = convertHangulToEnglish(rawSerial).trim().toUpperCase();
    if (!serial) return;

    // 0. 마스터 바코드(TOOL-1-20 등)가 출고 화면에서 찍힌 경우 무시
    if (isMasterBarcode(serial)) {
      playBeep(400, 0.2);
      showToast("품목 바코드입니다. 출고할 장비의 시리얼 번호 바코드를 스캔하십시오.", true);
      return;
    }

    // 1. 현재 화면에 이미 렌더링된 체크박스 중 시리얼 일치 항목 검색
    const allCbs = Array.from(document.querySelectorAll("input[type='checkbox'][name$='-inventories']"));
    const matchedCb = allCbs.find(cb => {
      const s = (cb.getAttribute('data-serial') || '').trim().toUpperCase();
      if (s && s === serial) return true;
      const lbl = document.querySelector(`label[for='${cb.id}']`);
      return lbl && lbl.textContent.trim().toUpperCase() === serial;
    });

    if (matchedCb) {
      const wasChecked = matchedCb.checked;
      matchedCb.checked = true;
      const row = matchedCb.closest("tr");
      if (row) updateQuantityLogic(row);

      const wrapper = matchedCb.closest("div");
      if (wrapper) {
        wrapper.style.backgroundColor = "rgba(16, 185, 129, 0.25)";
        wrapper.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      }
      playBeep(1800, 0.1);
      showToast(wasChecked ? `이미 선택된 시리얼입니다: ${serial}` : `출고 선택 완료: ${serial}`);
      return;
    }

    // 2. 화면에 없다면 -> API로 품목 정보 조회 후 행 탐색 또는 새 티켓(행) 추가
    fetch(`/inventory/barcode-api/lookup/?serial=${encodeURIComponent(serial)}`)
      .then(res => res.json())
      .then(data => {
        // 박스의 품목명(모델명) 바코드가 찍힌 경우 시리얼로 오인식하지 않고 즉시 차단!
        if (data.is_tool_model) {
          playBeep(400, 0.25);
          showToast(`품목명 바코드 제외: [${data.tool_name}]은 품목명입니다. 시리얼 바코드를 스캔하십시오.`, true);
          return;
        }

        if (!data.success || !data.found) {
          playBeep(300, 0.25);
          showToast(`미등록 시리얼: [${serial}]은 재고에 등록되지 않은 번호입니다.`, true);
          return;
        }

        if (!data.is_stock) {
          playBeep(300, 0.25);
          showToast(`출고 불가: [${serial}]은 이미 '${data.status}' 처리된 장비입니다.`, true);
          return;
        }

        const targetToolId = String(data.tool_id);
        let rows = getActiveTicketRows();

        // (A) 이미 동일한 품목(tool_id)이 선택되어 있거나 로딩 중인 행이 있는지 확인
        let targetRow = rows.find(r => {
          const toolSel = r.querySelector("select[name$='-tool']");
          return (toolSel && String(toolSel.value) === targetToolId) || r.dataset.pendingToolId === targetToolId;
        });

        if (targetRow) {
          updateInventoryOptions(targetRow, data.tool_id, data.serial);
          showToast(`출고 추가: [${data.tool_name}] S/N: ${data.serial}`);
          return;
        }

        // (B) 아직 브랜드/품목이 선택되지 않은 완전히 비어있는 행 찾기
        targetRow = rows.find(r => {
          const brandSel = r.querySelector("select[name$='-brand']");
          const toolSel = r.querySelector("select[name$='-tool']");
          return toolSel && !toolSel.value && (!brandSel || !brandSel.value) && !r.dataset.pendingToolId;
        });

        // (C) 비어있는 행이 없다면(이전 품목이 이미 들어있다면) -> 절대 덮어쓰지 않고 '새 티켓(행) 추가' 클릭!
        if (!targetRow) {
          const addRowBtn = document.querySelector(".add-row a, tr.add-row a, .inline-related .add-row a");
          if (addRowBtn) {
            addRowBtn.click();
            rows = getActiveTicketRows();
            targetRow = rows[rows.length - 1];
          }
        }

        if (targetRow) {
          targetRow.dataset.pendingToolId = targetToolId;
          if (!targetRow._pendingSerials) targetRow._pendingSerials = new Set();
          targetRow._pendingSerials.add(data.serial.trim().toUpperCase());

          const brandSelect = targetRow.querySelector("select[name$='-brand']");
          if (brandSelect && data.brand_id) {
            brandSelect.value = String(data.brand_id);
            updateToolOptions(targetRow, data.brand_id, data.tool_id, () => {
              updateInventoryOptions(targetRow, data.tool_id, data.serial);
            });
          } else {
            updateInventoryOptions(targetRow, data.tool_id, data.serial);
          }
          showToast(`티켓 추가: [${data.tool_name}] S/N: ${data.serial}`);
        }
      })
      .catch(err => console.error("Error looking up scanned serial:", err));
  }

  // URL 파라미터(?serial=...) 처리
  const urlParams = new URLSearchParams(window.location.search);
  const initialSerial = urlParams.get('serial');
  if (initialSerial) {
    setTimeout(() => {
      handleScannedSerial(initialSerial);
    }, 300);
  }

  // ── 출고날짜 오염 방어 ──
  const releaseDateInput = document.querySelector("input[name='release_date']");
  if (releaseDateInput && document.activeElement === releaseDateInput) {
    releaseDateInput.blur();
  }
  let initialReleaseDate = releaseDateInput ? releaseDateInput.value : "";

  // ── 글로벌 바코드 스캐너 리스너 (70ms 이하 스캔) ──
  let scanBuffer = [];
  let lastKeyTime = 0;
  const SCAN_INTERVAL = 70;

  window.addEventListener("keydown", function(e) {
    const activeEl = document.activeElement;
    if (activeEl && ['TEXTAREA'].includes(activeEl.tagName)) return;
    if (activeEl && activeEl.matches && activeEl.matches("input[name$='-usage_process']")) return;

    const now = performance.now();
    const gap = now - lastKeyTime;
    lastKeyTime = now;

    if (e.key === "Enter") {
      if (scanBuffer.length >= 3) {
        const scanned = scanBuffer.join("").trim();
        scanBuffer = [];
        e.preventDefault();
        e.stopPropagation();

        if (releaseDateInput && releaseDateInput.value !== initialReleaseDate) {
          releaseDateInput.value = initialReleaseDate;
        }

        handleScannedSerial(scanned);
      } else {
        scanBuffer = [];
      }
    } else if (e.key.length === 1) {
      if (gap <= SCAN_INTERVAL) {
        if (activeEl && activeEl.matches && activeEl.matches("input[name='release_date'], input[type='text'], input[type='search']")) {
          e.preventDefault();
        }
        scanBuffer.push(e.key);
      } else {
        scanBuffer = [e.key];
      }
    }
  });

  // ── 수동 드롭다운 및 수량 변경 이벤트 위임 ──
  document.body.addEventListener("change", function (e) {
    if (e.target.matches("select[name$='-brand']")) {
      const row = e.target.closest("tr");
      const toolSelect = row.querySelector("select[name$='-tool']");
      if (toolSelect) toolSelect.value = "";
      updateToolOptions(row, e.target.value);
      updateInventoryOptions(row, null);
    }

    if (e.target.matches("select[name$='-tool']")) {
      const row = e.target.closest("tr");
      updateInventoryOptions(row, e.target.value);
    }

    if (e.target.matches("input[type='checkbox'][name$='-inventories']")) {
      const row = e.target.closest("tr");
      updateQuantityLogic(row);
    }

    if (e.target.matches("input[name$='-quantity']")) {
      const row = e.target.closest("tr");
      const currentStockInput = row.querySelector("input[name$='-current_stock']");
      if (currentStockInput && currentStockInput.value) {
        const maxStock = parseInt(currentStockInput.value, 10) || 0;
        let val = parseInt(e.target.value, 10);
        if (!isNaN(val) && maxStock > 0 && val > maxStock) {
          e.target.value = maxStock;
          alert("입력한 수량이 현재 재고(" + maxStock + "개)를 초과하여 자동 조정되었습니다.");
        }
      }
    }
  });

  // 직접 입력한 수량은 현재 행의 재고 수를 넘지 않게 제한한다.
  document.body.addEventListener("input", function (e) {
    if (e.target.matches("input[name$='-quantity']")) {
      const row = e.target.closest("tr");
      const currentStockInput = row.querySelector("input[name$='-current_stock']");
      if (currentStockInput && currentStockInput.value) {
        const maxStock = parseInt(currentStockInput.value, 10) || 0;
        let val = parseInt(e.target.value, 10);
        if (!isNaN(val) && maxStock > 0 && val > maxStock) {
          e.target.value = maxStock;
        }
      }
    }
  });
});
