"""외부 공개 설정이 개발용 기본값으로 열리지 않는지 검증한다."""

import os
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.core.management.utils import get_random_secret_key
from django.test import SimpleTestCase

from .runtime import external_access, web_settings


class RuntimeTests(SimpleTestCase):
    """테스트 중인 서버 환경을 수정하지 않고 설정 함수만 호출한다."""

    @patch.dict(os.environ, {}, clear=True)
    def test_local_defaults(self):
        """기본값은 로컬만 허용하고 디버그 정보는 노출하지 않는다."""
        hosts, origins, key, debug = web_settings()
        self.assertIn("localhost", hosts)
        self.assertNotIn("*", hosts)
        self.assertFalse(external_access(hosts))
        self.assertFalse(origins)
        self.assertTrue(key)
        self.assertFalse(debug)

    @patch.dict(os.environ, {"ALLOWED_HOSTS": "erp.example.org"}, clear=True)
    def test_public_settings(self):
        """운영 키가 없거나 와일드카드를 허용한 설정은 서버 시작 전에 거부한다."""
        with self.assertRaises(ImproperlyConfigured):
            web_settings()
        os.environ["SECRET_KEY"] = get_random_secret_key()
        self.assertEqual(web_settings()[0], ["erp.example.org"])
        self.assertTrue(external_access(web_settings()[0]))
        os.environ["CSRF_TRUSTED_ORIGINS"] = "https://erp.example.org:8443"
        self.assertEqual(web_settings()[1], ["https://erp.example.org:8443"])
        for name, value in (
            ("ALLOWED_HOSTS", "https://erp.example.org"), ("ALLOWED_HOSTS", ".example.org"),
            ("ALLOWED_HOSTS", "erp.example.org:8080"), ("SECRET_KEY", "a" * 50),
            ("CSRF_TRUSTED_ORIGINS", "https://erp.example.org/login/"),
            ("CSRF_TRUSTED_ORIGINS", "https://erp.example.org:65536"),
            ("DEBUG", "True"), ("ALLOWED_HOSTS", "*"), ("CSRF_TRUSTED_ORIGINS", "https://*.example.org"),
        ):
            with patch.dict(os.environ, {name: value}), self.assertRaises(ImproperlyConfigured):
                web_settings()
