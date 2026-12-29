// AS·재고 입고 양식에서 품목을 선택하고 시리얼을 입력할 행을 결정한다.
InventoryScanner.inboundTools = function ({ playBeep, showToast: showToastNotification }) {
  const { convertHangulToEnglish } = InventoryScanner;

  // ── 품목 마스터 바코드에서 브랜드와 품목 번호 추출 ──
  function parseToolMasterBarcode(rawStr) {
    if (!rawStr) return { found: false };
    let s = convertHangulToEnglish(rawStr).toUpperCase().trim();
    s = s.replace(/[;_\-]/g, ':');

    // 쉼표로 구분된 토큰들 중 가장 마지막에 찍힌 마스터 바코드 탐색 (앞글자 T, TO, TOO 누락까지 모두 포착)
    const regexFull = /(?:T?O?O?L):(\d+):(\d+)/g;
    let match;
    let lastMatch = null;
    while ((match = regexFull.exec(s)) !== null) {
      lastMatch = match;
    }
    if (lastMatch) {
      return {
        found: true,
        brandId: lastMatch[1],
        toolId: lastMatch[2],
      };
    }

    const matchToolOnly = s.match(/(?:TOOL|OOL):(\d+)(?!:)/);
    if (matchToolOnly) {
      return {
        found: true,
        brandId: null,
        toolId: matchToolOnly[1],
      };
    }

    return { found: false };
  }

  // 쉼표로 나눈 입력에서 품목 코드만 제외한다.
  function stripMasterBarcodeTokens(rawStr) {
    if (!rawStr) return '';
    const converted = convertHangulToEnglish(rawStr).toUpperCase();
    const tokens = converted.split(',').map(t => t.trim()).filter(Boolean);
    const cleanTokens = tokens.filter(tok => {
      const norm = tok.replace(/[;_\-]/g, ':');
      if (/^(?:T?O?O?L)?:?\d+:\d+$/.test(norm)) return false;
      if (/^(?:T?O?O?L):\d+$/.test(norm)) return false;
      if (/(?:T?O?O?L):\d+:\d+/.test(norm)) return false;
      return true;
    });
    return cleanTokens.join(', ');
  }

  // ── 브랜드 -> 툴 목록 비동기 동적 갱신 ──
  function updateToolOptions(brandSelect, targetToolId = null, callback = null) {
    const row = brandSelect.closest("tr");
    if (!row) return;

    const toolSelect = row.querySelector("select[name$='-tool']");
    if (!toolSelect) return;

    const brandId = brandSelect.value;
    // 빈 행의 품목을 연속으로 바꿀 때 오래된 목록이 마지막 선택을 되돌리지 않게 한다.
    if (!targetToolId) delete row.dataset.pendingToolId;
    const currentSelection = () => brandSelect.value === brandId &&
      (row.dataset.pendingToolId || '') === String(targetToolId || '');
    if (!brandId) {
      toolSelect.innerHTML = '<option value="">---------</option>';
      if (callback) callback();
      return;
    }

    fetch(`/api/tools-by-brand/?brand_id=${brandId}`)
      .then((response) => response.json())
      .then((data) => {
        if (!currentSelection()) return;
        const currentToolId = targetToolId || toolSelect.value;
        toolSelect.innerHTML = '<option value="">---------</option>';

        if (data.tools && Array.isArray(data.tools)) {
          data.tools.forEach((tool) => {
            const option = document.createElement("option");
            option.value = tool.id;
            option.textContent = tool.model_name;
            if (String(tool.id) === String(currentToolId)) {
              option.selected = true;
            }
            toolSelect.appendChild(option);
          });
        }
        if (targetToolId) {
          toolSelect.value = String(targetToolId);
        }
        if (callback) callback();
      })
      .catch((err) => {
        if (!currentSelection()) return;
        console.error("Error fetching tools:", err);
        if (callback) callback();
      });
  }

  // 폼셋 복제용 빈 양식을 제외하고 현재 입력 가능한 행을 반환한다.
  function getActiveInboundRows() {
    return Array.from(
      document.querySelectorAll("tr.form-row:not(.empty-form), tr.has_original:not(.empty-form), tr.dynamic-inventories:not(.empty-form)")
    );
  }

  // 스캔 중 포커스가 바뀐 경우에도 품목 코드가 시리얼에 섞이지 않게 한다.
  function scrubAllSerialInputs() {
    document.querySelectorAll("input[name$='-serial'], input[name$='-serial_number']").forEach(inp => {
      const cleaned = stripMasterBarcodeTokens(inp.value);
      if (cleaned !== inp.value.replace(/^[, ]+|[, ]+$/g, '').trim()) {
        inp.value = cleaned ? cleaned + ', ' : '';
      }
    });
  }

  // ── 같은 품목의 행, 사용하지 않은 행, 새 행 순서로 선택 ──
  function handleToolMasterBarcode(brandId, toolId) {
    if (!toolId) return;

    // 모든 시리얼 입력창에서 마스터 바코드 찌꺼기(TOOL-1-20 등) 즉시 청소
    scrubAllSerialInputs();

    let targetRow = null;
    const allRows = getActiveInboundRows();

    // 1순위: 이미 동일한 품목(toolId)이 선택된 행이 있다면 그 행으로 포커스
    targetRow = allRows.find(r => {
      const tSel = r.querySelector("select[name$='-tool']");
      return (tSel && String(tSel.value) === String(toolId)) || r.dataset.pendingToolId === String(toolId);
    });

    // 2순위: 시리얼 번호가 아직 비어있고 '시리얼번호 없음'도 체크되지 않은 행이 있다면 무조건 그 행의 품목을 변경!
    // (시리얼을 안 찍고 품목 바코드만 연속으로 찍을 때 미사용 행을 재사용)
    if (!targetRow) {
      targetRow = allRows.find(r => {
        const sInp = r.querySelector("input[name$='-serial'], input[name$='-serial_number']");
        const noSerialCb = r.querySelector("input[name$='-no_serial_number'], input[name$='-no_serial']");
        const hasNoSerialChecked = noSerialCb && noSerialCb.checked;
        const cleanVal = sInp ? stripMasterBarcodeTokens(sInp.value) : '';
        return !hasNoSerialChecked && !cleanVal;
      });
    }

    // 3순위: 모든 기존 행에 이미 시리얼이 입력되어 있거나 '시리얼번호 없음'이 체크되어 있다면 -> 새 티켓(행) 추가!
    if (!targetRow) {
      const addRowBtn = document.querySelector(".add-row a, tr.add-row a, .inline-related .add-row a");
      if (addRowBtn) {
        addRowBtn.click();
        const updatedRows = getActiveInboundRows();
        targetRow = updatedRows[updatedRows.length - 1];
      } else if (allRows.length > 0) {
        targetRow = allRows[allRows.length - 1];
      }
    }

    if (!targetRow) return;

    targetRow.dataset.pendingToolId = String(toolId);
    const brandSelect = targetRow.querySelector("select[name$='-brand']");
    const toolSelect = targetRow.querySelector("select[name$='-tool']");
    const serialInput = targetRow.querySelector("input[name$='-serial'], input[name$='-serial_number']");

    // 포커스를 비동기 fetch 완료 후가 아니라 지금 즉시(0ms 동기식) 이동시켜 다음 스캔 시 타건이 쪼개지지 않게 방어!
    if (serialInput) {
      const cleanVal = stripMasterBarcodeTokens(serialInput.value);
      serialInput.value = cleanVal ? cleanVal + ', ' : '';
      serialInput.focus();
    }

    // 해당 브랜드의 품목 목록이 갱신되면 선택된 품목명을 알린다.
    function applySelection(bId, tId) {
      if (brandSelect && bId) {
        brandSelect.value = String(bId);
      }
      if (bId) {
        updateToolOptions(brandSelect, tId, function () {
          delete targetRow.dataset.pendingToolId;
          playBeep(2000, 0.08);

          const bText = brandSelect ? (brandSelect.options[brandSelect.selectedIndex]?.text || '') : '';
          const tText = toolSelect ? (toolSelect.options[toolSelect.selectedIndex]?.text || '') : '';
          showToastNotification(`품목 선택: ${bText} > ${tText}`);
        });
      }
    }

    if (brandId) {
      applySelection(brandId, toolId);
    } else {
      // 브랜드가 생략된 짧은 코드는 품목 번호로 브랜드를 조회한다.
      fetch(`/inventory/barcode-api/tool-info/?tool_id=${toolId}`)
        .then((res) => res.json())
        .then((data) => {
          if (targetRow.dataset.pendingToolId !== String(toolId)) return;
          if (data.success && data.brand_id) {
            applySelection(data.brand_id, toolId);
          } else {
            delete targetRow.dataset.pendingToolId;
          }
        })
        .catch((err) => {
          if (targetRow.dataset.pendingToolId !== String(toolId)) return;
          delete targetRow.dataset.pendingToolId;
          console.error("Error fetching tool info:", err);
        });
    }
  }

  return { parseToolMasterBarcode, stripMasterBarcodeTokens, updateToolOptions, handleToolMasterBarcode };
};
