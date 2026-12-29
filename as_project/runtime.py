"""개발용 기본값과 외부에 공개할 서버의 필수 설정을 구분한다."""

import os
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured
from django.core.management.utils import get_random_secret_key
from django.http.request import split_domain_port


def csv_setting(name, default=""):
    """쉼표로 나눈 환경 설정에서 공백과 빈 항목을 제외한다."""
    return [value.strip() for value in os.getenv(name, default).split(",") if value.strip()]


def enabled(name):
    """명시적으로 켠 기능만 활성화한다."""
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def external_access(hosts):
    """로컬 개발·테스트 주소 이외의 호스트가 있으면 HTTPS용 설정을 적용한다."""
    return not set(hosts).issubset({"localhost", "127.0.0.1", "[::1]", "testserver"})


def valid_origin(value):
    """저장 요청에 신뢰할 출처는 스킴과 호스트, 선택적 포트로만 구성한다."""
    try:
        parsed = urlsplit(value)
        domain, _ = split_domain_port(parsed.netloc)
        return (
            parsed.scheme in {"http", "https"}
            and bool(domain) and not domain.startswith(".")
            and parsed.port != 0
            and value == f"{parsed.scheme}://{parsed.netloc}"
        )
    except ValueError:
        return False


def web_settings():
    """로컬에서만 일회용 서명 키를 허용하고 외부 접속은 명시된 주소로 제한한다."""
    hosts = [host.lower() for host in csv_setting("ALLOWED_HOSTS", "localhost,127.0.0.1,[::1]")]
    origins = csv_setting("CSRF_TRUSTED_ORIGINS")
    if not hosts or any(h.startswith(".") or split_domain_port(h) != (h, "") for h in hosts):
        raise ImproperlyConfigured("ALLOWED_HOSTS에 포트 없이 실제 접속 호스트를 각각 지정하세요.")
    if not all(valid_origin(o) for o in origins):
        raise ImproperlyConfigured("CSRF_TRUSTED_ORIGINS에는 경로 없이 정확한 출처만 지정하세요.")

    key = os.getenv("SECRET_KEY", "")
    debug = enabled("DEBUG")
    if external_access(hosts):
        if len(key) < 50 or len(set(key)) < 5 or key.startswith("django-insecure-"):
            raise ImproperlyConfigured("운영 서버용 SECRET_KEY를 50자 이상으로 새로 설정하세요.")
        if debug:
            raise ImproperlyConfigured("외부 서버에서는 DEBUG=False로 설정하세요.")
    return hosts, origins, key or get_random_secret_key(), debug
