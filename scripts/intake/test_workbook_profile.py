"""가상 양식으로 구조 집계, 민감 정보 비공개와 손상 문서 처리를 검사한다."""

import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from scripts.intake import workbook_profile as profiler

WORKBOOK = """<workbook xmlns:r="urn:rels">
  <sheets>
    <sheet name="비공개_견적" r:id="second"/>
    <sheet name="비공개_거래명세" state="veryHidden" r:id="first"/>
  </sheets>
  <definedNames>
    <definedName name="_xlnm.Print_Area" localSheetId="0">비공개_인쇄영역</definedName>
    <definedName name="비공개_이름정의" hidden="true">비공개_범위</definedName>
  </definedNames>
</workbook>"""
FORM = """<worksheet xmlns:r="urn:rels">
  <dimension ref="A1:D5"/>
  <cols><col min="2" max="2" hidden="1"/></cols>
  <sheetData><row r="5">
    <c r="A5" t="inlineStr"><is><t>비공개_거래처</t></is></c>
    <c r="AA5"><f>비공개_수식()</f><v>753951</v></c>
  </row></sheetData>
  <mergeCells><mergeCell ref="A7:C9"/></mergeCells>
  <drawing r:id="image"/>
</worksheet>"""
FORM_PATH = "xl/worksheets/sheet2.xml"
PARTS = {
    "[Content_Types].xml": '<Types><Default Extension="xml" ContentType="application/xml"/></Types>',
    "_rels/.rels": """<Relationships>
        <Relationship Id="book" Type="urn/officeDocument" Target="xl/workbook.xml"/>
    </Relationships>""",
    "xl/workbook.xml": WORKBOOK,
    "xl/_rels/workbook.xml.rels": """<Relationships>
        <Relationship Id="first" Type="urn/worksheet" Target="/xl/worksheets/sheet1.xml"/>
        <Relationship Id="second" Type="urn/worksheet" Target="worksheets/sheet2.xml"/>
    </Relationships>""",
    "xl/worksheets/sheet1.xml": '<worksheet><dimension ref="A1:A1"/><sheetData/></worksheet>',
    FORM_PATH: FORM,
    "xl/worksheets/_rels/sheet2.xml.rels": """<Relationships>
        <Relationship Id="image" Type="urn/drawing" Target="../drawings/drawing1.xml"/>
        <Relationship Id="link" Type="urn/hyperlink" TargetMode="External"
                      Target="https://example.invalid/비공개_외부주소"/>
    </Relationships>""",
    "xl/drawings/drawing1.xml": """<x:wsDr xmlns:x="urn:drawing">
        <x:pic><x:cNvPr name="비공개_그림명" hidden="1"/></x:pic>
    </x:wsDr>""",
    "xl/media/비공개_이미지.png": b"PRIVATE_IMAGE",
    "xl/sharedStrings.xml": "<sst><si><t>비공개_품목</t></si></sst>",
}


class WorkbookProfileTest(unittest.TestCase):
    """표준 라이브러리로만 ZIP 양식을 만들고 터미널의 두 출력 채널을 확인한다."""

    def setUp(self) -> None:
        """기존 회사 자료와 분리된 임시 폴더를 사용한다."""
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "비공개_파일명.xlsx"

    def write(self, **overrides: str | bytes) -> None:
        """테스트마다 필요한 XML 항목만 바꿔 새 가상 양식을 만든다."""
        with ZipFile(self.path, "w", ZIP_DEFLATED) as archive:
            for key, value in (PARTS | overrides).items():
                archive.writestr(key, value)

    def output(self, expected: int = 0, *extra: str) -> str:
        """오류가 발생해도 파일명·거래처·수식·주소·이미지 등 원문이 없어야 한다."""
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = profiler.main([str(self.path), *extra])
        self.assertEqual(code, expected)
        self.assertEqual(stderr.getvalue(), "")
        text = stdout.getvalue()
        for marker in ("비공개", "753951", "example.invalid", "PRIVATE", str(self.path.parent)):
            self.assertNotIn(marker, text)
        if expected == 1:
            self.assertEqual(text.strip(), profiler.REVIEW)
        return text

    def test_summary_order_and_no_changes(self) -> None:
        """파일 번호와 다른 탭 순서, 숨은 시트, 인쇄 설정, 병합과 빈 범위를 검사한다."""
        self.write()
        original = self.path.read_bytes()
        summary = self.output()
        self.assertEqual(original, self.path.read_bytes())
        self.assertIn("시트 1 (표시)  사용 범위 끝 9행 27열  인쇄 설정 있음", summary)
        self.assertIn("병합 1개  수식 1개  그림 1개  숨긴 행·열 있음", summary)
        self.assertIn("시트 2 (매우 숨김)  사용 범위 끝 0행 0열  인쇄 설정 없음", summary)
        for warning in ("숨긴 이름 정의", "숨은 개체", "외부 연결", "이미지 등 미디어"):
            self.assertIn(warning, summary)

    def test_print_tags_and_hidden_rows(self) -> None:
        """시트 인쇄 태그와 숨긴 행도 별도 인쇄 영역 없이 집계한다."""
        self.write(**{
            "xl/workbook.xml": WORKBOOK.replace("veryHidden", "hidden"),
            "xl/worksheets/sheet1.xml": """<worksheet><sheetData>
              <row hidden="true"><c r="A1"/></row></sheetData><pageSetup/></worksheet>""",
        })
        line = self.output().splitlines()[2]
        self.assertIn("시트 2 (숨김)  사용 범위 끝 1행 1열  인쇄 설정 있음", line)
        self.assertIn("숨긴 행·열 있음", line)

    def test_attachments_and_links_not_opened(self) -> None:
        """매크로·그림·공유 문자열은 압축 해제하지 않고 외부 요청도 보내지 않는다."""
        self.path = self.path.with_suffix(".XLSM")
        self.write(**{"xl/vbaProject.bin": b"PRIVATE_MACRO", "xl/comments1.xml": b"PRIVATE_COMMENT"})
        open_part = ZipFile.open

        def only_structure(archive: ZipFile, member: str, mode: str):
            """검사에 불필요한 내용을 읽으면 실패시킨다."""
            self.assertNotIn(member, {"xl/vbaProject.bin", "xl/sharedStrings.xml", "xl/comments1.xml"})
            self.assertNotIn("/media/", member)
            return open_part(archive, member, mode)

        with patch.object(ZipFile, "open", only_structure), patch("socket.socket", side_effect=AssertionError):
            summary = self.output()
        for warning in ("매크로 지원 형식", "매크로 관련 항목", "메모 또는 포함 개체"):
            self.assertIn(warning, summary)

    def test_old_encrypted_or_incomplete(self) -> None:
        """구형 파일, 암호화 문서 외피, 읽기 오류와 잘못된 명령 인자를 구분한다."""
        self.output(1)
        self.path.write_bytes(bytes.fromhex("D0 CF 11 E0 A1 B1 1A E1") + b"PRIVATE")
        self.output(1)
        self.path = self.path.with_suffix(".xls")
        self.write()
        self.output(1)
        self.output(2, "비공개_추가인자")

    def test_bad_xml_and_external_targets(self) -> None:
        """DTD·외부 엔터티·깊은 중첩·손상 XML과 잘못된 내부 참조를 거부한다."""
        doctype = '<!DOCTYPE worksheet [<!ENTITY t SYSTEM "file:///PRIVATE">]>'
        for xml in (
            doctype + "<worksheet>&t;</worksheet>",
            (doctype + "<worksheet/>").encode("utf-16"),
            "<worksheet>" + "<a>" * 70 + "</a>" * 70 + "</worksheet>",
            "<worksheet>비공개_오류",
            '<worksheet><c r="XFE1"/></worksheet>',
        ):
            with self.subTest(size=len(xml)):
                self.write(**{FORM_PATH: xml})
                self.output(1)
        rels = "xl/_rels/workbook.xml.rels"
        self.write(**{rels: PARTS[rels].replace("worksheets/sheet2.xml", "../../PRIVATE")})
        self.output(1)

    def test_compression_and_size_limits(self) -> None:
        """비정상 압축률과 크기·개수 상한을 작은 가상 자료로 재현한다."""
        self.write(**{"xl/media/test": b"x" * (profiler.MIB + 1)})
        self.output(1)
        self.write()
        for limit in ("MAX_FILE", "MAX_TOTAL", "MAX_XML", "MAX_ENTRIES", "MAX_SHEETS"):
            with self.subTest(limit=limit), patch.object(profiler, limit, 1):
                self.output(1)


if __name__ == "__main__":
    unittest.main()
