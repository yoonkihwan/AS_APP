"""견적서·거래명세서의 구조만 표시한다. Excel과 Django를 실행하지 않는다.

저장소 루트에서 python -B -m scripts.intake.workbook_profile "로컬 양식.xlsx" 로 실행한다.
셀 값과 수식은 읽어 표시하지 않으며 검사 결과로 원본의 공유 가능 여부를 판정하지 않는다.
"""

import posixpath
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from xml.parsers import expat
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

MIB = 1024 * 1024
MAX_FILE = 24 * MIB
MAX_TOTAL = 64 * MIB
MAX_XML = 8 * MIB
MAX_ENTRIES = 1024
MAX_SHEETS = 200
WORKBOOK = "xl/workbook.xml"
USAGE = '사용법  python -B -m scripts.intake.workbook_profile "로컬 양식.xlsx"'
REVIEW = "별도 검토가 필요합니다. 로컬 파일의 형식·암호화·손상 여부와 용량을 확인하세요."
VISIBILITY = {"visible": "표시", "hidden": "숨김", "veryHidden": "매우 숨김"}
Handler = Callable[[str, dict[str, str]], None]


def _reject(*_args: object) -> None:
    """원문과 입력 경로가 예외 메시지에 섞이지 않도록 공통으로 중단한다."""
    raise ValueError(REVIEW)


def _yes(value: bool) -> str:
    """사용자 입력을 출력에 복사하지 않고 유무만 표시한다."""
    return "있음" if value else "없음"


class Package:
    """ZIP 내부 XML만 제한적으로 읽고 외부 주소는 열지 않는다."""

    def __init__(self, archive: ZipFile) -> None:
        """압축을 풀기 전에 항목 수·누적 크기·압축률·암호화 여부를 확인한다."""
        self.archive = archive
        self.warnings: set[str] = set()
        self.links: dict[tuple[str, str], str] = {}
        self.remaining = MAX_TOTAL
        names = archive.namelist()
        if len(names) > MAX_ENTRIES or len(names) != len(set(names)):
            _reject()
        if sum(item.file_size for item in archive.infolist()) > MAX_TOTAL:
            _reject()
        for item in archive.infolist():
            if item.flag_bits & 1 or item.compress_type not in {ZIP_STORED, ZIP_DEFLATED}:
                _reject()
            if item.file_size > max(MIB, 200 * item.compress_size):
                _reject()
            # 바이너리, 메모와 첨부 파일은 내용과 파일명을 공개하지 않는다.
            name = item.filename.lower()
            if "vbaproject" in name or "/macrosheets/" in name:
                self.warnings.add("매크로 관련 항목")
            if name.startswith(("xl/externallinks/", "xl/connections.", "xl/querytables/")):
                self.warnings.add("외부 연결")
            if name.startswith(("xl/comments", "xl/threadedcomments/", "xl/embeddings/", "xl/activex/")):
                self.warnings.add("메모 또는 포함 개체")
            if name.startswith("xl/media/"):
                self.warnings.add("이미지 등 미디어")
        self.scan("[Content_Types].xml", "Types", self._content_type)
        for name in names:
            if name.endswith(".rels"):
                self._relationships(name)

    def _content_type(self, _tag: str, attrs: dict[str, str]) -> None:
        """확장자를 바꾸거나 표준과 다른 경로에 매크로를 둔 경우도 표시한다."""
        kind = attrs.get("ContentType", "").lower()
        if "vba" in kind or "macro" in kind:
            self.warnings.add("매크로 관련 항목")

    def scan(self, name: str, root: str, visit: Handler) -> None:
        """텍스트 처리기 없이 태그만 검사한다. DTD·엔터티와 과도한 중첩은 거부한다."""
        size = self.archive.getinfo(name).file_size
        self.remaining -= size
        if size > MAX_XML or self.remaining < 0:
            _reject()
        depth = 0
        count = 0

        def start(tag: str, attrs: dict[str, str]) -> None:
            """루트를 확인하고 이름 공간 접두사를 제거한 뒤 구조 정보만 집계한다."""
            nonlocal depth, count
            local = tag.rsplit("}", 1)[-1]
            depth += 1
            count += 1
            if (depth == 1 and local != root) or depth > 64 or count > 300_000 or len(attrs) > 256:
                _reject()
            visit(local, {k.rsplit("}", 1)[-1]: v for k, v in attrs.items()})

        def end(_tag: str) -> None:
            """중첩 깊이를 원래대로 돌린다."""
            nonlocal depth
            depth -= 1

        parser = expat.ParserCreate(namespace_separator="}")
        parser.StartElementHandler = start
        parser.EndElementHandler = end
        parser.StartDoctypeDeclHandler = _reject
        parser.ExternalEntityRefHandler = _reject
        # 표기 크기를 신뢰해 한 번에 풀지 않는다. 디스크에 쓰지 않고 작은 단위로 검사한다.
        with self.archive.open(name, "r") as source:
            while chunk := source.read(64 * 1024):
                parser.Parse(chunk, False)
            parser.Parse(b"", True)

    def _relationships(self, name: str) -> None:
        """외부 연결은 유무만 기록하고 시트·그림의 ZIP 내부 참조만 보관한다."""
        folder, filename = posixpath.split(name)
        owner = posixpath.join(posixpath.dirname(folder), filename.removesuffix(".rels"))

        def link(tag: str, attrs: dict[str, str]) -> None:
            """경로가 절대 주소인 경우에도 ZIP의 루트를 기준으로만 찾는다."""
            if tag != "Relationship":
                return
            if attrs.get("TargetMode", "").lower() == "external":
                self.warnings.add("외부 연결")
                return
            if attrs["Type"].rsplit("/", 1)[-1] not in {"worksheet", "drawing"}:
                return
            key = owner, attrs["Id"]
            target = posixpath.normpath(posixpath.join(posixpath.dirname(owner), attrs["Target"]))
            if key in self.links or target.startswith("..") or ":" in target or "\\" in target:
                _reject()
            self.links[key] = target.lstrip("/")

        self.scan(name, "Relationships", link)


@dataclass
class Sheet:
    """워크시트의 사용 범위 끝과 인쇄·숨김·개체 수를 집계한다."""

    state: str
    rows: int = 0
    cols: int = 0
    formulas: int = 0
    merges: int = 0
    pictures: int = 0
    printing: bool = False
    hidden: bool = False

    def _extend(self, address: str) -> None:
        """서식 셀과 병합 범위의 마지막 주소를 Excel 행·열 번호로 변환한다."""
        match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", address.rsplit(":", 1)[-1])
        if not match:
            _reject()
        column = 0
        for letter in match[1]:
            column = column * 26 + ord(letter) - ord("A") + 1
        row = int(match[2])
        if column > 16_384 or row > 1_048_576:
            _reject()
        self.rows, self.cols = max(self.rows, row), max(self.cols, column)

    def read(self, package: Package, name: str) -> None:
        """셀·수식·병합·인쇄 태그를 세고 그림은 도형 정의에서 개수만 확인한다."""
        drawings = set()

        def visit(tag: str, attrs: dict[str, str]) -> None:
            """시트에 적힌 데이터와 수식·머리글의 본문은 받지 않는다."""
            if tag == "c":
                self._extend(attrs["r"])
            elif tag == "mergeCell":
                self.merges += 1
                self._extend(attrs["ref"])
            # 빈 문서에 기록되는 기본 범위는 실제 A1 셀이 있는 경우에만 센다.
            elif tag == "dimension" and attrs.get("ref") not in {"A1", "A1:A1"}:
                self._extend(attrs["ref"])
            elif tag == "f":
                self.formulas += 1
            elif tag in {"pageSetup", "pageMargins", "printOptions", "headerFooter", "rowBreaks", "colBreaks"}:
                self.printing = True
            elif tag in {"row", "col"} and attrs.get("hidden") in {"1", "true"}:
                self.hidden = True
            elif tag == "drawing":
                drawings.add(package.links[name, attrs["id"]])
            elif tag == "picture":
                self.pictures += 1
            elif tag in {"legacyDrawing", "legacyDrawingHF", "oleObjects", "controls"}:
                package.warnings.add("기타 그림·메모 또는 포함 개체")

        def picture(tag: str, attrs: dict[str, str]) -> None:
            """이미지 바이너리를 열지 않고 배치된 그림과 숨은 개체만 확인한다."""
            if tag == "pic":
                self.pictures += 1
            if attrs.get("hidden") in {"1", "true"}:
                package.warnings.add("숨은 개체")

        package.scan(name, "worksheet", visit)
        for drawing in drawings:
            package.scan(drawing, "wsDr", picture)
        if self.state != "visible" or self.hidden:
            package.warnings.add("숨긴 시트·행·열")

    def describe(self, number: int) -> str:
        """시트명 대신 통합문서 순서에 따른 번호와 정해진 항목만 출력한다."""
        return (
            f"시트 {number} ({VISIBILITY[self.state]})  사용 범위 끝 {self.rows}행 {self.cols}열  "
            f"인쇄 설정 {_yes(self.printing)}  병합 {self.merges}개  수식 {self.formulas}개  "
            f"그림 {self.pictures}개  숨긴 행·열 {_yes(self.hidden)}"
        )


def _summarize(package: Package) -> str:
    """실제 시트 순서에 맞춰 인쇄 영역·반복 제목 설정과 시트 구조를 합친다."""
    sheets = []
    print_settings = set()

    def workbook(tag: str, attrs: dict[str, str]) -> None:
        """시트 참조와 인쇄용 이름의 적용 범위만 보존한다."""
        if tag == "sheet":
            if len(sheets) >= MAX_SHEETS:
                _reject()
            sheets.append((package.links[WORKBOOK, attrs["id"]], attrs.get("state", "visible")))
        elif tag == "definedName":
            if attrs.get("name") in {"_xlnm.Print_Area", "_xlnm.Print_Titles"}:
                print_settings.add(attrs.get("localSheetId"))
            if attrs.get("hidden") in {"1", "true"}:
                package.warnings.add("숨긴 이름 정의")

    package.scan(WORKBOOK, "workbook", workbook)
    if not sheets:
        _reject()
    lines = [f"시트 {len(sheets)}개. 범위에는 서식·병합이 포함될 수 있습니다."]
    for i, (target, state) in enumerate(sheets):
        sheet = Sheet(state, printing=str(i) in print_settings)
        sheet.read(package, target)
        lines.append(sheet.describe(i + 1))
    if package.warnings:
        lines.append("주의  " + ", ".join(sorted(package.warnings)))
    lines.append("숨은 내용은 일부만 확인합니다. 공유 전 원본을 별도로 검토하세요.")
    return "\n".join(lines)


def profile(path: Path) -> str:
    """지정한 로컬 통합문서 하나를 읽기 전용으로 검사하고 실패 원문을 숨긴다."""
    try:
        if path.suffix.lower() not in {".xlsx", ".xlsm"} or str(path).startswith(("//", "\\\\")):
            _reject()
        if not path.is_file() or path.stat().st_size > MAX_FILE:
            _reject()
        with ZipFile(path, "r") as archive:
            package = Package(archive)
            if path.suffix.lower() == ".xlsm":
                package.warnings.add("매크로 지원 형식")
            return _summarize(package)
    except Exception:
        # 파일·XML·ZIP 예외에는 거래처명, 파일명, 외부 주소가 섞일 수 있다.
        raise ValueError(REVIEW) from None


def main(argv: list[str] | None = None) -> int:
    """입력 경로와 잘못 전달한 옵션도 터미널에 다시 표시하지 않는다."""
    args = sys.argv[1:] if argv is None else argv
    if args in (["-h"], ["--help"]):
        print(USAGE)
        return 0
    if len(args) != 1:
        print(USAGE)
        return 2
    try:
        print(profile(Path(args[0])))
    except ValueError:
        # 일부만 처리한 문서를 성공한 것으로 오인하지 않도록 전체 요약을 보류한다.
        print(REVIEW)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
