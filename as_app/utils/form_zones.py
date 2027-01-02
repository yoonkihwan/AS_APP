"""원본 인쇄본의 정적 범위를 준비 도구와 PDF 인쇄에서 함께 사용한다."""

# 원본 PDF 좌측 위 기준 포인트. 승인된 공급자 블록은 직인과 로고를 포함한다.
QUOTE = {
    "quote-title": (203, 48, 396, 84),
    "quote-seller": (255, 85, 571, 237),
    "quote-columns": (35, 242, 561, 262),
}
STATEMENT = {
    "sheet-title": (200, 44, 363, 86),
    "sheet-seller": (291, 105, 577, 202),
    "sheet-columns": (15, 206, 577, 242),
    "sheet-sign": (225, 756, 369, 786),
}


REPAIR = {
    "repair-title": (196, 48, 400, 85),
    "repair-seller": (249, 87, 591, 261),
    "repair-columns": (12, 267, 583, 288),
}
FIXED = {**QUOTE, **STATEMENT, **REPAIR}
