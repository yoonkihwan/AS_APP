// 출고 양식의 품목별 재고 목록, 체크박스 및 수량을 동기화한다.
InventoryScanner.outboundRows = function (playBeep) {
  // ── 브랜드 -> 툴 -> 시리얼 목록 로드 ──
  function updateToolOptions(row, brandId, targetToolId = null, onComplete = null) {
    const toolSelect = row.querySelector("select[name$='-tool']");
    if (!toolSelect) return;

    if (!brandId) {
      toolSelect.innerHTML = '<option value="">---------</option>';
      if (onComplete) onComplete();
      return;
    }

    fetch(`/api/tools-by-brand/?brand_id=${brandId}`)
      .then((response) => response.json())
      .then((data) => {
        const currentToolId = targetToolId || toolSelect.value;
        toolSelect.innerHTML = '<option value="">---------</option>';

        data.tools.forEach((tool) => {
          const option = document.createElement("option");
          option.value = tool.id;
          option.textContent = tool.model_name;
          if (String(tool.id) === String(currentToolId)) {
            option.selected = true;
          }
          toolSelect.appendChild(option);
        });

        if (targetToolId) {
          toolSelect.value = String(targetToolId);
        }

        if (onComplete) onComplete();
      })
      .catch((err) => {
        console.error("Error fetching tools:", err);
        if (onComplete) onComplete();
      });
  }

  // 재고 응답이 오기 전에 추가로 스캔된 번호도 기존 체크 목록과 합친다.
  function updateInventoryOptions(row, toolId, targetSerial = null) {
    const inventoryTd = row.querySelector(".field-inventories");
    if (!inventoryTd) return;

    const currentStockInput = row.querySelector("input[name$='-current_stock']");
    const rowPrefix = row.id || "";

    if (targetSerial) {
      if (!row._pendingSerials) row._pendingSerials = new Set();
      row._pendingSerials.add(targetSerial.trim().toUpperCase());
    }

    if (!toolId) {
      Array.from(inventoryTd.querySelectorAll('input[type="checkbox"]')).forEach(cb => {
        const wrapperDiv = cb.closest('div');
        if (wrapperDiv) wrapperDiv.remove();
      });
      if (currentStockInput) currentStockInput.value = "0";
      updateQuantityLogic(row);
      return;
    }

    fetch(`/api/inventory-by-tool/?tool_id=${toolId}`)
      .then((response) => response.json())
      .then((data) => {
        delete row.dataset.pendingToolId;

        const existingCheckboxes = Array.from(inventoryTd.querySelectorAll('input[type="checkbox"]'));
        const checkedValues = existingCheckboxes.filter(cb => cb.checked).map(cb => String(cb.value));
        const checkedSerials = existingCheckboxes
          .filter(cb => cb.checked && cb.getAttribute('data-serial'))
          .map(cb => cb.getAttribute('data-serial').trim().toUpperCase());

        if (row._pendingSerials) {
          row._pendingSerials.forEach(s => {
            if (!checkedSerials.includes(s)) checkedSerials.push(s);
          });
          row._pendingSerials.clear();
        }

        existingCheckboxes.forEach(cb => {
          const wrapperDiv = cb.closest('div');
          if (wrapperDiv) wrapperDiv.remove();
        });

        const count = data.inventory.length;
        if (currentStockInput) currentStockInput.value = count;

        let container = inventoryTd.querySelector('.dynamic-checkbox-container');
        if (!container) {
          container = document.createElement('div');
          container.className = 'dynamic-checkbox-container';
          container.style.marginTop = '8px';
          container.style.maxHeight = '150px';
          container.style.overflowY = 'auto';
          inventoryTd.appendChild(container);
        } else {
          container.innerHTML = '';
        }

        data.inventory.forEach((inv, index) => {
          const wrapper = document.createElement("div");
          wrapper.style.display = "flex";
          wrapper.style.alignItems = "center";
          wrapper.style.marginBottom = "4px";
          wrapper.style.padding = "2px 4px";
          wrapper.style.borderRadius = "4px";
          wrapper.style.transition = "background-color 0.3s ease";

          const cb = document.createElement("input");
          cb.type = "checkbox";
          cb.name = rowPrefix + "-inventories";
          cb.value = inv.id;
          cb.id = rowPrefix + "-inventories_" + index;
          const invSerial = (inv.serial || '').trim();
          cb.setAttribute('data-serial', invSerial);

          if (
            checkedValues.includes(String(inv.id)) ||
            (invSerial && checkedSerials.includes(invSerial.toUpperCase()))
          ) {
            cb.checked = true;
            wrapper.style.backgroundColor = "rgba(16, 185, 129, 0.2)";
          }

          const lbl = document.createElement("label");
          lbl.htmlFor = cb.id;
          lbl.textContent = invSerial ? ` ${invSerial}` : ` S/N: 없음 (${inv.id.substring(0, 8)}...)`;
          lbl.style.marginLeft = "8px";
          lbl.style.fontSize = "0.875rem";
          lbl.style.cursor = "pointer";

          wrapper.appendChild(cb);
          wrapper.appendChild(lbl);
          container.appendChild(wrapper);
        });

        updateQuantityLogic(row);

        if (targetSerial) {
          playBeep(1800, 0.12);
        }
      })
      .catch((err) => {
        delete row.dataset.pendingToolId;
        console.error("Error fetching inventory:", err);
      });
  }

  // 시리얼이 있는 품목은 체크 수로 계산하고 무시리얼 재고만 수량을 직접 입력한다.
  function updateQuantityLogic(row) {
    const quantityInput = row.querySelector("input[name$='-quantity']");
    if (!quantityInput) return;

    let hasSerial = false;
    let hasItems = false;
    const allLabels = row.querySelectorAll(".field-inventories label");
    if (allLabels.length > 0) {
      hasItems = true;
      allLabels.forEach(lbl => {
        if (!lbl.textContent.includes("S/N: 없음")) {
          hasSerial = true;
        }
      });
    }

    const checkedBoxes = row.querySelectorAll("input[type='checkbox'][name$='-inventories']:checked");
    const selectedCount = checkedBoxes.length;

    quantityInput.style.backgroundColor = 'transparent';
    quantityInput.style.color = 'inherit';

    if (!hasItems || hasSerial) {
      quantityInput.readOnly = true;
      quantityInput.style.pointerEvents = 'none';
      quantityInput.style.opacity = '0.5';

      if (hasSerial) {
        row.querySelectorAll("input[type='checkbox'][name$='-inventories']").forEach(cb => {
          cb.disabled = false;
        });
      }

      if (selectedCount > 0) {
        quantityInput.value = selectedCount;
      } else {
        quantityInput.value = 1;
      }
    } else {
      quantityInput.readOnly = false;
      quantityInput.style.pointerEvents = 'auto';
      quantityInput.style.opacity = '1';

      row.querySelectorAll("input[type='checkbox'][name$='-inventories']").forEach(cb => {
        cb.disabled = true;
        cb.checked = false;
      });
    }
  }

  // 관리 화면에서 복제용으로 보관한 빈 행은 선택 대상에서 뺀다.
  function getActiveTicketRows() {
    return Array.from(
      document.querySelectorAll("tr.form-row:not(.empty-form), tr.dynamic-tickets:not(.empty-form)")
    );
  }

  return { updateToolOptions, updateInventoryOptions, updateQuantityLogic, getActiveTicketRows };
};
