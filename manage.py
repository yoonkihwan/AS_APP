#!/usr/bin/env python
"""AS_APP의 Django 관리 명령을 실행한다."""
import os
import sys


def main():
    """개발 서버 기본 포트를 지정하고 Django 명령행으로 전달한다."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "as_project.settings")
    try:
        from django.core.management import execute_from_command_line
        
        # 기본 실행 포트를 8001로 고정하여 비디오 매니저(8000번 포트)와 겹치는 문제 원천 차단
        from django.core.management.commands.runserver import Command as runserver
        runserver.default_port = "8001"
        
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
