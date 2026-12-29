"""Windows 장치나 실서버를 열지 않고 바코드 에이전트의 설정 초기화만 검증한다."""

import runpy
import sys
from configparser import ConfigParser
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
LOCAL_URL = "http://127.0.0.1:8001"


class AgentSettingsTests(TestCase):
    """실제 설치 폴더와 분리된 임시 경로에서 최초 실행과 기존 설정 유지를 검사한다."""

    def setUp(self):
        """에이전트 실행 파일 옆에 설정을 두는 배포 구조를 재현한다."""
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.config = self.folder / "agent_config.ini"

    def load_settings(self) -> dict:
        """Windows API는 대체하고 메인 실행부를 호출하지 않은 채 초기 설정만 읽는다."""
        with (
            patch.dict(sys.modules, winsound=MagicMock()),
            patch("ctypes.windll", create=True),
            patch("ctypes.WINFUNCTYPE", create=True),
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "executable", str(self.folder / "barcode_agent.exe")),
        ):
            return runpy.run_path(str(SCRIPTS / "barcode_agent.py"))

    def test_first_run_creates_local_config_only(self):
        """설정 파일이 없으면 로컬 접속 주소로 시작하고 같은 값을 기록한다."""
        self.assertEqual(self.load_settings()["SERVER_URL"], LOCAL_URL)
        saved = ConfigParser()
        saved.read(self.config, encoding="utf-8")
        self.assertEqual(saved["SETTINGS"]["server_url"], LOCAL_URL)

    def test_existing_server_and_options_survive_both_encodings(self):
        """한글 주석을 포함한 기존 배포 파일을 읽고 원본을 바꾸지 않는다."""
        for encoding in ("utf-8-sig", "cp949"):
            with self.subTest(encoding=encoding):
                data = (
                    "[SETTINGS]\nserver_url = https://localhost:8443/\n"
                    "# 작업대 설정\nmin_serial_length = 6\nmax_key_interval_sec = 0.05\nbeep_on_scan = False\n"
                ).encode(encoding)
                self.config.write_bytes(data)
                values = self.load_settings()
                self.assertEqual(values["SERVER_URL"], "https://localhost:8443")
                self.assertEqual(values["MIN_LENGTH"], 6)
                self.assertEqual(values["MAX_INTERVAL"], 0.05)
                self.assertFalse(values["BEEP_ENABLED"])
                self.assertEqual(self.config.read_bytes(), data)

    def test_missing_or_corrupt_settings_are_never_overwritten(self):
        """주소 누락이나 파싱 실패 시 일부만 읽힌 서버 주소에 연결하지 않고 파일은 보존한다."""
        for data in (
            b"",
            b"[OTHER]\nserver_url = https://localhost:8443\n",
            b"[SETTINGS]\nmin_serial_length = 6\n",
            b"[SETTINGS]\nserver_url = \n",
            b"[SETTINGS]\nserver_url = https://localhost:8443\ninvalid line\n",
            b"[SETTINGS]\nserver_url = https://localhost:8443\n\xff\xff",
        ):
            with self.subTest(data=data):
                self.config.write_bytes(data)
                self.assertEqual(self.load_settings()["SERVER_URL"], LOCAL_URL)
                self.assertEqual(self.config.read_bytes(), data)

    def test_unreadable_numbers_keep_connection_settings(self):
        """잘못된 시간·길이 항목은 기본값으로 대체하고 서버 주소와 원본 파일을 보존한다."""
        data = b"[SETTINGS]\nserver_url = https://localhost:8443/\nmin_serial_length = text\nmax_key_interval_sec = NaN\n"
        self.config.write_bytes(data)
        values = self.load_settings()
        self.assertEqual(values["SERVER_URL"], "https://localhost:8443")
        self.assertEqual((values["MIN_LENGTH"], values["MAX_INTERVAL"]), (4, 0.065))
        self.assertEqual(self.config.read_bytes(), data)

    def test_config_created_concurrently_is_preserved(self):
        """파일 확인 직후 다른 실행에서 설정을 만들었어도 내용을 덮어쓰지 않는다."""
        original = b"[SETTINGS]\nserver_url = https://localhost:8443\n"
        self.config.write_bytes(original)
        with patch("os.path.exists", return_value=False):
            self.load_settings()
        self.assertEqual(self.config.read_bytes(), original)
