// AS 및 장비 입고 등록의 연속 스캔과 무시리얼 입력을 연결한다.
document.addEventListener("DOMContentLoaded", function () {
  const { convertHangulToEnglish } = InventoryScanner;
  const feedback = InventoryScanner.createFeedback("barcode-toast", "#059669", 0.12);
  const { playBeep, showToast: showToastNotification } = feedback;
  const { parseToolMasterBarcode, stripMasterBarcodeTokens, updateToolOptions, handleToolMasterBarcode }
    = InventoryScanner.inboundTools(feedback);

  // ── 페이지 내 모든 시리얼 중복 검사 헬퍼 ──
  function isSerialAlreadyEnteredOnPage(serial, currentField = null) {
    const s = serial.trim().toUpperCase();
    if (!s) return false;
    const inputs = document.querySelectorAll("input[name$='-serial'], input[name$='-serial_number']");
    for (const inp of inputs) {
      if (inp === currentField) continue;
      const tokens = stripMasterBarcodeTokens(inp.value).split(',').map(t => t.trim()).filter(Boolean);
      if (tokens.includes(s)) {
        return true;
      }
    }
    return false;
  }

  // 늦은 조회 결과가 이후 입력이나 다른 행을 덮어쓰지 않도록 해당 번호만 제외한다.
  function removeScannedSerial(field, serial) {
    const parts = field.value.split(',');
    const index = parts.findIndex(part => part.trim() === serial);
    if (index < 0) return;
    parts.splice(index, 1);
    field.value = parts.join(',').trimStart();
  }

  // 다음 스캔이나 직접 입력이 시작되면 이전 요청에 따른 자동 화면 이동은 취소한다.
  let scanRevision = 0;

  // 엔터를 받은 시점에 시리얼을 구분한다. 조회 응답 순서와 입력 순서는 다를 수 있다.
  async function validateAndAppendSerial(field, targetSerial, existingTokens) {
    const row = field.closest("tr");
    const revision = ++scanRevision;
    const isCurrent = () => revision === scanRevision && document.activeElement === field;

    // 1) 마스터 바코드 조각인지 한 번 더 검증
    const parsed = parseToolMasterBarcode(targetSerial);
    if (parsed.found) {
      field.value = existingTokens.length > 0 ? existingTokens.join(', ') + ', ' : '';
      handleToolMasterBarcode(parsed.brandId, parsed.toolId);
      return;
    }

    // 2) 현재 입력란 내부 중복 검사
    if (existingTokens.includes(targetSerial)) {
      field.value = existingTokens.length > 0 ? existingTokens.join(', ') + ', ' : '';
      showToastNotification(`중복 시리얼: [${targetSerial}]은 이미 입력되어 있습니다.`, true);
      playBeep(400, 0.25);
      return;
    }

    // 3) 페이지 전체 다른 행 중복 검사
    if (isSerialAlreadyEnteredOnPage(targetSerial, field)) {
      field.value = existingTokens.length > 0 ? existingTokens.join(', ') + ', ' : '';
      showToastNotification(`중복 시리얼: [${targetSerial}]은 다른 행에 이미 입력되어 있습니다.`, true);
      playBeep(400, 0.25);
      return;
    }

    // 다음 번호가 바로 이어져도 방금 입력한 번호와 합쳐지지 않게 먼저 구분자를 넣는다.
    field.value = [...existingTokens, targetSerial].join(', ') + ', ';
    field.focus();
    field.setSelectionRange(field.value.length, field.value.length);

    let data;
    try {
      const response = await fetch(`/inventory/barcode-api/lookup/?serial=${encodeURIComponent(targetSerial)}`);
      if (!response.ok) throw new Error("조회 실패");
      data = await response.json();
    } catch (_) {
      // 입력은 보존한다. 저장 시 서버에서 중복 여부를 다시 검증한다.
      showToastNotification("시리얼 조회가 지연됩니다. 저장 전 번호를 확인해 주세요.", true);
      return;
    }
    // 작업자가 지우거나 시리얼 없음으로 바꾼 행을 조회 응답으로 복원하지 않는다.
    if (!field.isConnected || !field.value.split(',').some(part => part.trim() === targetSerial)) return;

    if (data.is_tool_model) {
      removeScannedSerial(field, targetSerial);
      const toolSelect = row?.querySelector("select[name$='-tool']");
      if (isCurrent() && toolSelect && !toolSelect.value && data.brand_id && data.tool_id) {
        handleToolMasterBarcode(data.brand_id, data.tool_id);
      } else {
        playBeep(400, 0.25);
        showToastNotification(`품목명 바코드 제외: [${data.tool_name}]은 품목명이므로 시리얼에서 제외되었습니다.`, true);
      }
      return;
    }
    if (data.found && data.is_stock) {
      removeScannedSerial(field, targetSerial);
      if (!isCurrent()) {
        showToastNotification(`재고 확인: [${targetSerial}]은 입고에서 제외했습니다.`, true);
        return;
      }
      showToastNotification(`재고 확인: [${targetSerial}] 출고 등록 화면으로 이동합니다.`, true);
      playBeep(1000, 0.15);
      setTimeout(() => {
        if (isCurrent()) {
          // 재고 확인 후의 기존 자동 분기는 작업 탭의 수동 이동 확인창을 띄우지 않는다.
          document.dispatchEvent(new Event('inventory:scan-route'));
          window.location.href = `/inventory/tool_inventory/outboundbatch/add/?serial=${encodeURIComponent(targetSerial)}`;
        }
      }, 600);
      return;
    }
    playBeep(1400, 0.08);
  }

  // ── 글로벌 & 시리얼 인풋 통합 스캔 버퍼 ──
  let scanBuffer = [];
  let lastKeyTime = 0;
  const SCAN_INTERVAL = 70;

  // 영문 대문자로 치환하되 현재 커서와 선택 범위를 보존한다.
  document.body.addEventListener("input", function (e) {
    scanRevision++;
    if (e.target.matches("input[name$='-serial'], input[name$='-serial_number']")) {
      const raw = e.target.value;
      const converted = convertHangulToEnglish(raw).toUpperCase();
      if (raw !== converted) {
        const start = e.target.selectionStart;
        const end = e.target.selectionEnd;
        e.target.value = converted;
        try {
          e.target.setSelectionRange(start, end);
        } catch (_) {}
      }
    }
  });

  // 한글 조합 완료 이벤트로 들어온 글자도 같은 규칙으로 변환한다.
  document.body.addEventListener("compositionend", function (e) {
    if (e.target.matches("input[name$='-serial'], input[name$='-serial_number']")) {
      e.target.value = convertHangulToEnglish(e.target.value).toUpperCase();
    }
  });

  // 엔터가 양식을 제출하지 않도록 막고 품목 코드와 시리얼을 분기한다.
  document.body.addEventListener("keydown", function (e) {
    if (e.target.matches("input[name$='-serial'], input[name$='-serial_number']")) {
      if (e.key === "Enter") {
        e.preventDefault();
        e.stopPropagation();

        // 만약 포커스 이동 직전 window scanBuffer에 앞글자가 찍혔다면 복원 결합
        const now = performance.now();
        let prefix = "";
        if (scanBuffer.length > 0 && (now - lastKeyTime) < 150) {
          prefix = scanBuffer.join("");
        }
        scanBuffer = [];

        const raw = (prefix + e.target.value).trim();
        const converted = convertHangulToEnglish(raw).toUpperCase();

        // 1) 품목 마스터 바코드(TOOL-1-20 등) 감지
        const parsed = parseToolMasterBarcode(converted);
        if (parsed.found) {
          const cleaned = stripMasterBarcodeTokens(converted);
          e.target.value = cleaned ? cleaned + ', ' : '';
          handleToolMasterBarcode(parsed.brandId, parsed.toolId);
          return;
        }

        // 2) 일반 시리얼 번호 처리
        if (converted) {
          const cleanStr = stripMasterBarcodeTokens(converted);
          const serialTokens = cleanStr.split(',').map(s => s.trim()).filter(Boolean);
          if (serialTokens.length === 0) {
            e.target.value = '';
            return;
          }
          const targetSerial = serialTokens[serialTokens.length - 1];
          const existingTokens = serialTokens.slice(0, -1);
          validateAndAppendSerial(e.target, targetSerial, existingTokens);
        }
      }
    }
  });

  // ── 글로벌 바코드 인터셉터 (포커스가 시리얼 인풋에 없을 때) ──
  window.addEventListener("keydown", function (e) {
    const activeEl = document.activeElement;
    if (activeEl && activeEl.matches && activeEl.matches("input[name$='-serial'], input[name$='-serial_number']")) {
      return;
    }
    if (activeEl && ['TEXTAREA'].includes(activeEl.tagName)) {
      return;
    }

    const now = performance.now();
    const gap = now - lastKeyTime;
    lastKeyTime = now;

    if (e.key === "Enter") {
      if (scanBuffer.length >= 3) {
        const rawScanned = scanBuffer.join("").trim();
        scanBuffer = [];
        e.preventDefault();
        e.stopPropagation();

        const converted = convertHangulToEnglish(rawScanned).toUpperCase();
        const parsed = parseToolMasterBarcode(converted);
        if (parsed.found) {
          handleToolMasterBarcode(parsed.brandId, parsed.toolId);
          return;
        }

        // 현재 포커스 가능한 시리얼 인풋 탐색
        const allInputs = Array.from(
          document.querySelectorAll("tr:not(.empty-form) input[name$='-serial']:not([disabled]), tr:not(.empty-form) input[name$='-serial_number']:not([disabled])")
        );
        const targetInput = allInputs[allInputs.length - 1];
        if (targetInput) {
          const existingTokens = stripMasterBarcodeTokens(targetInput.value).split(',').map(s => s.trim()).filter(Boolean);
          validateAndAppendSerial(targetInput, converted, existingTokens);
        }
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
  });

  // ── 시리얼 없음 체크박스 제어 및 URL 파라미터 처리 ──
  function toggleSerialFields(row) {
    if (!row) return;
    const noSerialCheckbox = row.querySelector("input[name$='-no_serial_number'], input[name$='-no_serial']");
    const quantityField = row.querySelector("input[name$='-quantity']");
    const serialField = row.querySelector("input[name$='-serial_number'], input[name$='-serial']");

    if (noSerialCheckbox && quantityField && serialField) {
      const isChecked = noSerialCheckbox.checked;
      if (isChecked) {
        quantityField.disabled = false;
        quantityField.readOnly = false;
        quantityField.style.opacity = "1";
        quantityField.style.pointerEvents = "auto";
        quantityField.style.backgroundColor = "";

        serialField.disabled = true;
        serialField.readOnly = true;
        serialField.style.opacity = "0.3";
        serialField.style.pointerEvents = "none";
        serialField.value = "";
      } else {
        quantityField.disabled = false;
        quantityField.readOnly = true;
        quantityField.style.opacity = "0.5";
        quantityField.style.pointerEvents = "none";
        quantityField.style.backgroundColor = "#f3f4f6";
        quantityField.value = "1";

        serialField.disabled = false;
        serialField.readOnly = false;
        serialField.style.opacity = "1";
        serialField.style.pointerEvents = "auto";
      }
    }
  }

  document.querySelectorAll("tr.form-row, tr.dynamic-inventories").forEach(row => {
    toggleSerialFields(row);
  });

  // 브랜드 변경과 시리얼 없음 선택은 해당 행에만 적용한다.
  document.body.addEventListener("change", function (e) {
    if (e.target.matches("select[name$='-brand']")) {
      const row = e.target.closest("tr");
      const toolSelect = row.querySelector("select[name$='-tool']");
      if (toolSelect) toolSelect.value = "";
      updateToolOptions(e.target);
    } else if (e.target.matches("input[name$='-no_serial_number'], input[name$='-no_serial']")) {
      const row = e.target.closest("tr");
      toggleSerialFields(row);
    }
  });

  // 관리자가 복제한 새 행의 입력 가능 상태를 초기화한다.
  document.addEventListener("formset:added", function (event) {
    toggleSerialFields(event.target);
  });

  // URL 파라미터(?serial=..., ?initial_master=...) 처리
  const urlParams = new URLSearchParams(window.location.search);
  const initialMaster = urlParams.get('initial_master');
  const initialSerial = urlParams.get('serial');

  if (initialMaster) {
    const parsed = parseToolMasterBarcode(initialMaster);
    if (parsed.found) {
      setTimeout(() => {
        handleToolMasterBarcode(parsed.brandId, parsed.toolId);
      }, 100);
    }
  }

  if (initialSerial) {
    const firstSerialInput = document.querySelector("input[name$='-serial'], input[name$='-serial_number']");
    if (firstSerialInput) {
      // 에이전트가 전달한 첫 번호를 즉시 넣어 다음 스캔이 사라지지 않게 한다.
      validateAndAppendSerial(firstSerialInput, convertHangulToEnglish(initialSerial).trim().toUpperCase(), []);
    }
  }
});
