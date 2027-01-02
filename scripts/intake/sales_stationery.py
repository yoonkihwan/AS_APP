"""대조한 A4 인쇄본에서 수신처·품목·금액이 없는 고정 영역만 비공개로 준비한다."""

import argparse
import os
from pathlib import Path

from as_app.utils.form_zones import QUOTE, REPAIR, STATEMENT


def collect(path: Path, areas: dict, checks: dict) -> dict[str, bytes]:
    """양식이 다른 문서의 오사용을 막고 PDF 객체나 이전 입력을 복사하지 않는다."""
    import pymupdf

    with pymupdf.open(path) as document:
        if not document.is_pdf or len(document) != 1:
            raise ValueError("단일 페이지 원본 PDF를 지정하세요.")
        page = document[0]
        if abs(page.rect.width - 595) > 1 or abs(page.rect.height - 842) > 1 or page.rotation:
            raise ValueError("세로 A4 양식의 크기와 회전을 확인하세요.")
        for bounds, expected in checks.items():
            text = "".join(page.get_text(clip=pymupdf.Rect(bounds)).split())
            if expected not in text:
                raise ValueError(f"선택한 원본의 {expected} 위치가 기준 양식과 다릅니다.")
        return {
            name: page.get_pixmap(matrix=pymupdf.Matrix(5, 5), clip=pymupdf.Rect(box), annots=False).tobytes("png")
            for name, box in areas.items()
        }


def main() -> None:
    """담당자가 지정한 파일만 읽는다. 새 폴더를 만들고 원본과 기존 설정은 변경하지 않는다."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("quote", type=Path)
    parser.add_argument("statement", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--repair", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
        parser.error("공급자 정보와 직인이 들어 있으므로 저장소와 웹 공개 경로 밖을 선택하세요.")
    files = collect(args.quote, QUOTE, {
        (200, 43, 400, 87): "見積書", (36, 241, 182, 262): "Description",
        (465, 240, 562, 262): "Remark", (35, 704, 135, 729): "특기사항",
    })
    files.update(collect(args.statement, STATEMENT, {
        (200, 44, 364, 86): "거래명세서", (38, 206, 168, 242): "DESCRIPTION",
        (501, 205, 578, 242): "備考", (17, 580, 40, 601): "20", (303, 600, 412, 620): "공급가액",
    }))
    if args.repair:
        files.update(collect(args.repair, REPAIR, {
            (190, 43, 406, 87): "見積書", (12, 266, 173, 289): "Description",
            (482, 265, 586, 289): "Remark", (14, 700, 145, 723): "특기사항",
        }))
    args.output.mkdir(mode=0o700)
    for name, data in files.items():
        (args.output / f"{name}.png").write_bytes(data)


if __name__ == "__main__":
    main()
