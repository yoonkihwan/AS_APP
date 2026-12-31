"""가상 거래만 넣은 전용 SQLite로 납품 검토본을 실행한다. 기존 서버 설정은 사용하지 않는다."""

import errno
import logging
import os
import secrets
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "review-data" / "delivery.sqlite3"


def prepare() -> str:
    """로컬 주소와 전용 DB를 강제하고 이전 검토 결과를 유지한다."""
    DB_PATH.parent.mkdir(exist_ok=True)
    os.environ.update(
        DJANGO_SETTINGS_MODULE="as_project.settings", DATABASE_URL="sqlite:///:memory:",
        SECRET_KEY=secrets.token_urlsafe(56), DEBUG="False", ALLOWED_HOSTS="127.0.0.1",
        CSRF_TRUSTED_ORIGINS="", TRUST_PROXY_HTTPS="False", SECURE_SSL_REDIRECT="False",
        SECURE_HSTS_SECONDS="0", SECURE_HSTS_PRELOAD="False", SECURE_HSTS_INCLUDE_SUBDOMAINS="False",
    )
    import django
    from django.conf import settings

    # Windows의 드라이브 문자와 경로 안 특수문자를 URL 해석 결과에 의존하지 않는다.
    settings.DATABASES["default"] = {
        "ENGINE": "django.db.backends.sqlite3", "NAME": DB_PATH, "OPTIONS": {"transaction_mode": "IMMEDIATE"},
    }
    settings.SESSION_COOKIE_NAME = "delivery_review_session"
    settings.CSRF_COOKIE_NAME = "delivery_review_csrf"
    settings.DELIVERY_REVIEW = True
    # 검토본은 StaticFilesHandler가 앱별 원본을 읽는다. 운영용 정적 파일 수집 경로를 참조하지 않는다.
    settings.MIDDLEWARE = [
        item for item in settings.MIDDLEWARE if item != "whitenoise.middleware.WhiteNoiseMiddleware"
    ]
    django.setup()
    logging.getLogger("django.server").setLevel(logging.WARNING)

    from django.core.management import call_command
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Permission
    from django.db import connection, transaction
    from delivery.demo_data import seed_examples
    from delivery.demo_closing import seed_closing_examples

    if connection.vendor != "sqlite" or Path(connection.settings_dict["NAME"]).resolve() != DB_PATH.resolve():
        raise RuntimeError("검토용 DB 경로를 확인하세요.")
    call_command("migrate", interactive=False, verbosity=0)
    password = secrets.token_hex(5)
    with transaction.atomic():
        user, new = get_user_model().objects.get_or_create(
            username="demo", defaults={"is_staff": True, "first_name": "납품 검토"},
        )
        user.set_password(password)
        user.save()
        user.user_permissions.add(Permission.objects.get(content_type__app_label="delivery", codename="use_delivery"))
        if new:
            seed_examples(user)
            seed_closing_examples(user)
    return password


def main() -> None:
    """서버가 준비된 후에만 로컬 브라우저를 열고 실행 중인 창에 접속 정보를 표시한다."""
    from django.core.servers.basehttp import ThreadedWSGIServer, WSGIRequestHandler
    from django.contrib.staticfiles.handlers import StaticFilesHandler
    from django.core.wsgi import get_wsgi_application

    class TrialHandler(WSGIRequestHandler):
        """로그인 안내가 터미널에서 사라지지 않도록 정상 요청 로그를 생략한다."""

        def log_message(self, fmt, *args):
            """오류가 난 요청만 남긴다."""
            if len(args) > 1 and str(args[1]).startswith(("4", "5")):
                super().log_message(fmt, *args)

    print("검토용 프로그램을 준비합니다. 처음 실행할 때는 잠시 기다리세요.", flush=True)
    with ThreadedWSGIServer(("127.0.0.1", 8712), TrialHandler) as server:
        password = prepare()
        server.set_app(StaticFilesHandler(get_wsgi_application()))
        url = "http://127.0.0.1:8712/"
        print(f"\n납품 · AS 검토용    {url}\n\n아이디     demo\n비밀번호   {password}\n", flush=True)
        print("로그인 후 [납품 관리], [AS 관리] 또는 [완료 대장 · 월마감]을 선택하세요. 재시작할 때 비밀번호만 바뀝니다.")
        print("이 창을 열어 두세요. 종료하려면 Ctrl+C를 누르세요.", flush=True)
        if "--no-browser" not in sys.argv:
            webbrowser.open(url)
        server.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("검토를 종료합니다.")
    except OSError as exc:
        if exc.errno != errno.EADDRINUSE and getattr(exc, "winerror", None) != 10048:
            raise
        sys.exit("8712 포트를 이미 사용 중입니다. 먼저 연 검토 창에서 접속 정보를 확인하세요.")
