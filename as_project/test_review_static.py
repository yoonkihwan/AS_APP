"""검토용 정적 자산 캐시의 버전 교체와 업무 데이터 캐시 금지 경계를 확인한다."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from django.conf import settings
from django.contrib.auth import get_user_model
from django.templatetags.static import static
from django.test import TestCase, override_settings

from .review_static import configure_review_static


def _review_options() -> dict:
    """실제 서버 설정을 바꾸지 않고 검토 실행기가 쓰는 옵션만 준비한다."""
    options = SimpleNamespace(STORAGES=settings.STORAGES, MIDDLEWARE=settings.MIDDLEWARE)
    configure_review_static(options)
    return vars(options)


@override_settings(**_review_options())
class ReviewStaticTests(TestCase):
    """수집 없이 실제 요청과 동일한 경로로 정적 자산과 로그인 화면을 가져온다."""

    def test_changed_version_and_fallback(self):
        """같은 초에 크기가 같은 파일을 다시 저장해도 바뀐 주소와 최신 내용을 받는다."""
        with TemporaryDirectory() as folder, self.settings(STATICFILES_DIRS=[folder]):
            path = Path(folder) / "review-sample.css"
            path.write_bytes(b"b{color:red}")
            old = static(path.name)
            self.assertIn("?v=", old)
            # 스트림을 끝까지 읽으면 Django 테스트 클라이언트가 요청과 파일을 한 번만 닫는다.
            response = self.client.get(old)
            self.assertEqual(b"".join(response.streaming_content), b"b{color:red}")
            self.assertEqual(response["Cache-Control"], "private, max-age=86400")
            stamp = path.stat().st_mtime_ns + 1_000_000
            path.write_bytes(b"b{color:tan}")
            os.utime(path, ns=(stamp, stamp))
            new = static(path.name)
            self.assertNotEqual(old, new)
            response = self.client.get(new)
            self.assertEqual(b"".join(response.streaming_content), b"b{color:tan}")
            for url in (old, new.split("?")[0]):
                response = self.client.get(url)
                self.assertEqual(b"".join(response.streaming_content), b"b{color:tan}")
                self.assertIn("max-age=0", response["Cache-Control"])
                self.assertIn("ETag", response)
                cached = self.client.get(url, HTTP_IF_NONE_MATCH=response["ETag"])
                self.assertEqual(cached.status_code, 304)

    def test_pages_keep_private_headers(self):
        """업무 페이지의 캐시 금지를 유지하고 공통 메뉴의 글꼴과 스크립트만 재사용한다."""
        font = static("unfold/fonts/material-symbols/Material-Symbols-Outlined.woff2")
        script = static("as_app/js/sidebar.js")
        self.assertNotContains(self.client.get("/"), font)
        self.client.force_login(get_user_model().objects.create_superuser("asset_reviewer"))
        for url in ("/", "/admin/", "/inventory/", "/delivery/", "/master/master_data/company/"):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertIn("no-store", response["Cache-Control"])
                self.assertContains(response, font, count=1)
                self.assertContains(response, script)
        for url, age in ((font, 600), (script, 86400)):
            response = self.client.get(url)
            self.assertTrue(b"".join(response.streaming_content))
            self.assertEqual(response["Cache-Control"], f"private, max-age={age}")
            self.assertFalse(response.cookies)
            cached = self.client.get(url, HTTP_IF_NONE_MATCH=response["ETag"])
            self.assertEqual(cached.status_code, 304)
            self.assertEqual(cached["Cache-Control"], f"private, max-age={age}")
