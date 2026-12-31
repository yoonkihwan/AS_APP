const ticketsData = JSON.parse(document.getElementById('estimateForm').dataset.tickets);

// 입력란의 따옴표와 기호를 HTML 속성으로 해석하지 않게 표시할 때만 변환한다.
function inputValue(value) {
    return String(value ?? '').replaceAll('&', '&amp;').replaceAll('"', '&quot;')
        .replaceAll('<', '&lt;').replaceAll('>', '&gt;');
}

// 견적 데이터 원본은 PDF 요청에 쓰고 화면에는 입력란에 맞게 변환한 값을 넣는다.
function renderTickets() {
    const container = document.getElementById('ticketsContainer');
    container.innerHTML = '';

    ticketsData.forEach((ticket, t_idx) => {
        let partsHtml = ticket.parts.map((part, p_idx) => `
            <tr class="part-row">
                <td><input type="text" class="form-input" value="${inputValue(part.name)}" onchange="updatePart(${t_idx}, ${p_idx}, 'name', this.value)"></td>
                <td><input type="text" class="form-input" value="${inputValue(part.code)}" onchange="updatePart(${t_idx}, ${p_idx}, 'code', this.value)"></td>
                <td><input type="number" class="form-input text-center w-20" value="${inputValue(part.quantity)}" min="1" onchange="updatePart(${t_idx}, ${p_idx}, 'quantity', this.value)"></td>
                <td><input type="number" class="form-input text-right w-32" value="${inputValue(part.unit_price)}" min="0" onchange="updatePart(${t_idx}, ${p_idx}, 'unit_price', this.value)"></td>
                <td class="text-right font-medium part-amount dark:text-gray-300" style="color: #334155;">${parseInt(part.amount).toLocaleString()}</td>
                <td><input type="text" class="form-input" value="${inputValue(part.remark)}" onchange="updatePart(${t_idx}, ${p_idx}, 'remark', this.value)"></td>
                <td class="text-center"><button type="button" class="btn-icon btn-danger" onclick="removePart(${t_idx}, ${p_idx})" title="삭제">❌</button></td>
            </tr>
        `).join('');

        if (ticket.parts.length === 0) {
            partsHtml = `<tr><td colspan="7" class="text-center text-gray-400 py-4 dark:text-slate-500">부품 내역이 없습니다. 하단에서 항목을 추가하세요.</td></tr>`;
        }

        let ticketHtml = `
            <div class="ticket-card">
                <div class="ticket-header">
                    <div class="grid-3">
                        <div>
                            <label style="font-size: 0.75rem; font-weight: 600; margin-bottom: 0.25rem; display: block; color: var(--text-muted, #64748b);">업체명</label>
                            <input type="text" class="form-input" style="font-weight: 600;" value="${inputValue(ticket.company_name)}" onchange="updateTicket(${t_idx}, 'company_name', this.value)">
                        </div>
                        <div>
                            <label style="font-size: 0.75rem; font-weight: 600; margin-bottom: 0.25rem; display: block; color: var(--text-muted, #64748b);">모델명 (제 목)</label>
                            <input type="text" class="form-input" style="font-weight: 600;" value="${inputValue(ticket.model_name)}" onchange="updateTicket(${t_idx}, 'model_name', this.value)">
                        </div>
                        <div>
                            <label style="font-size: 0.75rem; font-weight: 600; margin-bottom: 0.25rem; display: block; color: var(--text-muted, #64748b);">시리얼 번호</label>
                            <input type="text" class="form-input" value="${inputValue(ticket.serial_number)}" onchange="updateTicket(${t_idx}, 'serial_number', this.value)">
                        </div>
                    </div>
                </div>
                <div>
                    <table class="parts-table">
                        <thead>
                            <tr>
                                <th>Description (품명)</th>
                                <th>Model (코드)</th>
                                <th class="text-center w-20">Qty</th>
                                <th class="text-right w-32">Unit Price</th>
                                <th class="text-right w-32">Amount</th>
                                <th>Remark (비고)</th>
                                <th class="w-16"></th>
                            </tr>
                        </thead>
                        <tbody>
                            ${partsHtml}
                        </tbody>
                        <tfoot>
                            <tr>
                                <td colspan="7" style="padding: 1rem; border-bottom: none;">
                                    <button type="button" class="btn-add" onclick="addPart(${t_idx})">+ 항목 추가</button>
                                </td>
                            </tr>
                        </tfoot>
                    </table>
                </div>
                <div style="background: #f8fafc; padding: 1rem 1.25rem; border-top: 1px solid #e2e8f0; display: flex; justify-content: space-between; align-items: center;" class="dark:bg-slate-900 dark:border-slate-700">
                    <div style="font-size: 0.8rem; color: #64748b;" class="dark:text-slate-400">
                        ※ ${ticket.is_free ? '무상 수리로 고객 청구액은 0원입니다.' : '최종네고가는 부가세 별도 공급가액입니다.'}
                    </div>
                    <div class="text-right">
                        <div style="font-size: 0.875rem; color: #475569; margin-bottom: 0.5rem;" class="dark:text-slate-400">
                            <span>TOTAL: </span>
                            <span style="display:inline-block; width:100px; font-weight: 700; color: #1e293b;" class="dark:text-slate-200">
                                ${parseInt(ticket.total_price).toLocaleString()}
                            </span>
                        </div>
                        <div style="font-size: 1rem; font-weight: 700; color: #4f46e5;" class="dark:text-indigo-400">
                            최종네고가:
                            <input type="number" class="form-input" style="display:inline-block; width: 8rem; margin-left: 0.5rem; text-align: right; font-weight: 700;" min="0" step="1" ${ticket.is_free ? 'readonly' : ''} value="${inputValue(ticket.nego_price)}" onchange="updateTicket(${t_idx}, 'nego_price', this.value)">
                        </div>
                    </div>
                </div>
            </div>
        `;
        container.innerHTML += ticketHtml;
    });
    // 검토본에서는 거래명세서와 월마감에도 사용하는 수량과 금액만 표시한다.
    if (document.getElementById('estimateForm').dataset.review === 'true') {
        container.querySelectorAll('input[type="number"]').forEach(input => { input.readOnly = true; });
        container.querySelectorAll('.btn-icon, tfoot').forEach(button => button.remove());
    }
}

// 품목 합계에서 10% 할인 후 소수점 이하는 버린다.
function calculateTotal(t_idx) {
    let ticket = ticketsData[t_idx];
    ticket.total_price = 0;
    ticket.parts.forEach(part => {
        part.amount = parseInt(part.quantity) * parseInt(part.unit_price) || 0;
        ticket.total_price += part.amount;
    });
    ticket.nego_price = ticket.is_free ? 0 : Math.floor(ticket.total_price * 9 / 10);
    renderTickets();
}

// 수량이나 단가를 바꿀 때만 합계를 다시 산정한다.
function updatePart(t_idx, p_idx, field, value) {
    if (field === 'quantity' || field === 'unit_price') {
        ticketsData[t_idx].parts[p_idx][field] = parseInt(value) || 0;
        calculateTotal(t_idx);
    } else {
        ticketsData[t_idx].parts[p_idx][field] = value;
    }
}

// 현재 출력할 견적에서만 선택 품목을 뺀다.
function removePart(t_idx, p_idx) {
    ticketsData[t_idx].parts.splice(p_idx, 1);
    calculateTotal(t_idx);
}

// 단가가 비어 있는 품목을 마지막에 추가한다.
function addPart(t_idx) {
    ticketsData[t_idx].parts.push({
        name: "",
        code: "",
        quantity: 1,
        unit_price: 0,
        amount: 0,
        remark: ""
    });
    calculateTotal(t_idx);
}

// 입력한 최종 네고가 또는 상단의 고객·장비 정보를 반영한다.
function updateTicket(t_idx, field, value) {
    if (field === 'nego_price') {
        ticketsData[t_idx][field] = parseInt(value) || 0;
    } else {
        ticketsData[t_idx][field] = value;
    }
}

// 수정 사항은 원본 정비 기록을 덮지 않고 PDF 출력 요청에만 전달한다.
document.getElementById('estimateForm').addEventListener('submit', function (e) {
    // PDF 미리보기 전용 네고와 월마감 기준 수리비의 차이를 발행 전에 명시한다.
    if (ticketsData.some(t => t.nego_price !== t.billing_supply)
            && !confirm('견적 금액이 AS 청구액과 다릅니다. 거래명세서와 월마감에는 원래 수리비를 사용합니다. PDF만 발행할까요?')) {
        e.preventDefault();
        return;
    }
    if (ticketsData.some(t => !t.parts.length || t.parts.some(part => !part.name.trim() || part.quantity < 1))) {
        e.preventDefault();
        alert('장비마다 품명과 수량이 있는 부품이나 공임을 한 줄 이상 입력하세요.');
        return;
    }
    document.getElementById('estimate_data').value = JSON.stringify(ticketsData);
});

// 서버가 제공한 최초 견적 목록을 렌더링한다.
document.addEventListener('DOMContentLoaded', function () {
    renderTickets();
});
