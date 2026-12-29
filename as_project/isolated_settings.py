"""마이그레이션으로 빈 메모리 DB를 구성하는 로컬 테스트 전용 설정이다."""

import os

# 운영 DB 주소나 도메인이 남아 있어도 실제 서버에 접속하지 않는다.
os.environ.update(
    DATABASE_URL="sqlite:///:memory:",
    SECURE_SSL_REDIRECT="False", TRUST_PROXY_HTTPS="False", SECURE_HSTS_SECONDS="0",
    SECURE_HSTS_INCLUDE_SUBDOMAINS="False", SECURE_HSTS_PRELOAD="False",
    ALLOWED_HOSTS="testserver",
    CSRF_TRUSTED_ORIGINS="",
    DEBUG="False",
)
from .settings import *  # noqa: E402,F403
