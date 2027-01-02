"""정적 파일을 수집하지 않는 검토 실행기에서만 원본 CSS와 JS를 버전별로 재사용한다."""

import os
from functools import lru_cache

from django.conf import LazySettings
from django.contrib.staticfiles import finders
from django.contrib.staticfiles.storage import StaticFilesStorage
from django.http import HttpRequest, HttpResponse
from whitenoise.middleware import WhiteNoiseMiddleware


@lru_cache(maxsize=256)
def _source_path(name: str) -> str:
    """설치된 앱을 순서대로 찾는 작업은 파일마다 한 번만 하고 없는 파일은 저장하지 않는다."""
    path = finders.find(name)
    if not path:
        raise FileNotFoundError(name)
    return path


def _version(name: str) -> str:
    """파일 저장 직후 같은 이름으로 다시 조회해도 바뀐 버전 주소를 돌려준다."""
    if name.endswith((".css", ".js")):
        try:
            stat = os.stat(_source_path(name))
        except FileNotFoundError:
            # 편집 중 이동한 파일은 다음 화면에서 다시 찾는다.
            _source_path.cache_clear()
            return ""
        return f"v={stat.st_mtime_ns:x}-{stat.st_size:x}"
    return ""


class ReviewStaticStorage(StaticFilesStorage):
    """운영용 manifest와 별개로 검토본의 정적 파일 태그에만 버전을 붙인다."""

    def url(self, name: str) -> str:
        """CSS에서 상대 경로로 읽는 글꼴과 미리 읽는 글꼴은 같은 주소를 사용한다."""
        url = super().url(name)
        version = _version(name)
        return f"{url}?{version}" if version else url


class ReviewStaticMiddleware(WhiteNoiseMiddleware):
    """WhiteNoise가 실제 정적 파일을 찾은 경우에만 브라우저 캐시를 허용한다."""

    def serve(self, static_file, request: HttpRequest) -> HttpResponse:
        """구버전 주소와 일반 파일은 매번 재검증하고 현재 버전으로 요청한 파일만 재사용한다."""
        response = super().serve(static_file, request)
        if response.status_code not in (200, 304):
            return response
        name = request.path_info.removeprefix(self.static_prefix)
        version = _version(name)
        if version and request.META.get("QUERY_STRING") == version:
            response["Cache-Control"] = "private, max-age=86400"
        elif name.endswith(".woff2"):
            # 패키지에 포함된 글꼴은 CSS 상대 경로에 버전이 없어 짧게 재사용한다.
            response["Cache-Control"] = "private, max-age=600"
        return response


def configure_review_static(settings: LazySettings) -> None:
    """검토본 시작 시 django.setup() 전에 적용한다. runserver에서는 --nostatic으로 실행한다."""
    settings.STATIC_ROOT = None
    settings.WHITENOISE_USE_FINDERS = True
    settings.WHITENOISE_AUTOREFRESH = True
    settings.WHITENOISE_MAX_AGE = 0
    settings.STORAGES = {
        **settings.STORAGES,
        "staticfiles": {"BACKEND": "as_project.review_static.ReviewStaticStorage"},
    }
    # 검토 사이트의 업무 데이터 캐시 금지 정책과 정적 파일 응답을 분리한다.
    settings.MIDDLEWARE = ["as_project.review_static.ReviewStaticMiddleware"] + [
        item for item in settings.MIDDLEWARE if item != "whitenoise.middleware.WhiteNoiseMiddleware"
    ]
