"""사내 업무 사이트가 공유하는 Django 설정이다."""

import os
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from django.templatetags.static import static

# 기존 Unfold 설정 문자열과 외부에서 가져오는 콜백 이름을 유지한다.
from .navigation import (  # noqa: F401
    dashboard_callback, site_header_callback, site_symbol_callback, site_title_callback,
)
from .runtime import enabled, external_access, web_settings

BASE_DIR = Path(__file__).resolve().parent.parent

# 실제 업체의 로고·직인이 담긴 고정 양식은 웹 공개 경로 밖에서만 읽는다.
SALES_FORM_DIR = os.getenv("AS_APP_SALES_FORM_DIR", "")


# 인터넷 접속 주소와 운영 키는 서버 환경에서 주입한다.
ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS, SECRET_KEY, DEBUG = web_settings()

# 외부 접속 시 로그인과 CSRF 쿠키는 HTTPS로만 보낸다.
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = external_access(ALLOWED_HOSTS)
# 중계 서버가 요청 헤더를 덮어쓰고 HTTPS를 검증하는 구성에서만 신뢰한다.
if enabled("TRUST_PROXY_HTTPS"):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = enabled("SECURE_SSL_REDIRECT")
SECURE_HSTS_SECONDS = int(os.getenv("SECURE_HSTS_SECONDS", "0"))
# 하위 도메인 전부의 HTTPS 운영을 확인한 뒤 서버에서 각각 명시할 때만 켠다.
SECURE_HSTS_INCLUDE_SUBDOMAINS = enabled("SECURE_HSTS_INCLUDE_SUBDOMAINS")
SECURE_HSTS_PRELOAD = enabled("SECURE_HSTS_PRELOAD")


# 업무 앱은 기존 관리자 등록 순서를 유지한다.

INSTALLED_APPS = [
    "unfold",
    "unfold.contrib.filters",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "import_export",
    "simple_history",
    "master_data",
    "as_app",
    "tool_inventory",
    "delivery",
    "hr_app",  # 기존 근태 기록과 마이그레이션을 보존한다.
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "simple_history.middleware.HistoryRequestMiddleware",
]

ROOT_URLCONF = "as_project.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "as_project.wsgi.application"


# 개발 DB와 운영 DB 연결
# https://docs.djangoproject.com/en/5.2/ref/settings/#databases

if os.environ.get("DATABASE_URL"):
    DATABASES = {"default": dj_database_url.config(conn_max_age=600)}
elif os.name == "nt":
    # 기존 Windows 로컬 개발은 SQLite를 유지한다.
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}
else:
    # 라즈베리파이 설정 누락 시 빈 DB나 다른 DB로 연결되는 것을 방지한다.
    raise ImproperlyConfigured("서버 환경에 기존 DB를 가리키는 DATABASE_URL을 설정하세요.")


# ──────────────────────────────────────────────
# 인증 백엔드 (업무 권한과 계정 관리 권한 분리)
# ──────────────────────────────────────────────
AUTHENTICATION_BACKENDS = [
    "as_project.backends.StaffFullAccessBackend",
]


# 비밀번호 검증
# https://docs.djangoproject.com/en/5.2/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


# 언어와 시간대
# https://docs.djangoproject.com/en/5.2/topics/i18n/

LANGUAGE_CODE = "ko-kr"

TIME_ZONE = "Asia/Seoul"

USE_I18N = True

USE_TZ = True


# 정적 파일 수집 위치
# https://docs.djangoproject.com/en/5.2/howto/static-files/

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
# 외부 서비스는 파일 내용이 바뀌면 새 주소를 사용한다. 운영 전 collectstatic이 필요하다.
# 로컬 개발과 테스트에서는 원본 경로를 유지해 수집 전에도 양식 검사가 가능하다.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "whitenoise.storage.CompressedManifestStaticFilesStorage"
            if external_access(ALLOWED_HOSTS)
            else "django.contrib.staticfiles.storage.StaticFilesStorage"
        ),
    },
}

# 자동 생성하는 기본키 형식
# https://docs.djangoproject.com/en/5.2/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ──────────────────────────────────────────────
# Django Unfold 설정
# ──────────────────────────────────────────────
UNFOLD = {
    "SITE_TITLE": "as_project.settings.site_title_callback",
    "SITE_HEADER": "as_project.settings.site_header_callback",
    "SITE_SYMBOL": "as_project.settings.site_symbol_callback",
    "DASHBOARD_CALLBACK": "as_project.settings.dashboard_callback",
    # 운영체제의 야간 설정과 이전 브라우저 선택에 영향받지 않는 공통 색상이다.
    "THEME": "light",
    "BORDER_RADIUS": "6px",
    "COLORS": {
        "primary": {
            "50": "#eff6fc", "100": "#dfedf8", "200": "#bdd8ef", "300": "#8abbe0",
            "400": "#4797c9", "500": "#196da5", "600": "#0b538c", "700": "#0b4679",
            "800": "#10395e", "900": "#122f4d", "950": "#0c2035",
        },
        "base": {
            "50": "#f4f7fa", "100": "#eef3f7", "200": "#dfe6ee", "300": "#c8d3de",
            "400": "#8495a7", "500": "#617387", "600": "#40536a", "700": "#31475f",
            "800": "#243951", "900": "#182f46", "950": "#102439",
        },
    },
    "STYLES": [
        lambda request: static("as_app/css/mobile_fix.css"),
        lambda request: static("as_app/css/workspace.css"),
        lambda request: static("as_app/css/admin_light.css"),
    ],
    "SIDEBAR": {
        "show_search": False,
        "show_all_applications": False,
        "navigation": [],  # 공통 사이드바에서 권한과 활성 메뉴를 한 번만 계산한다.
    },
}
