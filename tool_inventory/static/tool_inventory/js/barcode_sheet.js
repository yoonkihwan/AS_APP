let currentBrandFilter = 'all';

// 서버에서 지정한 품목 코드를 CODE128로 변환한 뒤 화면과 인쇄용으로 함께 쓴다.
document.addEventListener("DOMContentLoaded", function() {
    document.querySelectorAll(".barcode").forEach(function(el) {
        const val = el.getAttribute("data-value");
        try {
            JsBarcode(el, val, {
                format: "CODE128",
                width: 1.4,
                height: 40,
                displayValue: false,
                margin: 2,
                background: "#ffffff",
                lineColor: "#000000"
            });
        } catch (err) {
            console.error("Barcode render error:", val, err);
        }
    });
});

// 활성 브랜드와 검색어를 모두 만족하는 품목만 화면과 인쇄물에 남긴다.
function applyFilters() {
    const query = (document.getElementById('tool-search-input')?.value || '').trim().toLowerCase();
    const sections = document.querySelectorAll('.brand-section');

    sections.forEach(section => {
        const matchesBrand = (currentBrandFilter === 'all' || section.id === currentBrandFilter);
        if (!matchesBrand) {
            section.style.display = 'none';
            return;
        }

        const items = section.querySelectorAll('.tool-item');
        let visibleCount = 0;
        items.forEach(item => {
            const modelName = item.getAttribute('data-model') || '';
            const brandName = item.getAttribute('data-brand') || '';
            if (!query || modelName.includes(query) || brandName.includes(query)) {
                item.style.display = 'flex';
                visibleCount++;
            } else {
                item.style.display = 'none';
            }
        });

        section.style.display = visibleCount > 0 ? 'block' : 'none';
    });
}

// 선택한 브랜드에 강조 표시를 옮기고 검색 결과를 갱신한다.
function filterBrand(brandId, btnEl) {
    currentBrandFilter = brandId;
    document.querySelectorAll('.filter-btn').forEach(btn => btn.classList.remove('active'));
    if (btnEl) btnEl.classList.add('active');
    applyFilters();
}

// 검색어가 바뀌면 기존 브랜드 필터를 유지한다.
function filterBySearch() {
    applyFilters();
}
