"""ASGI 서버가 Django 애플리케이션을 불러오는 진입점이다."""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "as_project.settings")

application = get_asgi_application()
