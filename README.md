# AS_APP 사내 업무 시스템

라즈베리파이에서 운영하는 Django 웹 시스템이다. 현재 사내 업무와 보존할 자료는 [사내 사용 범위](docs/operations/usage.md)에서 관리한다. 개발을 시작할 때 [AGENTS.md](AGENTS.md)에서 작업에 필요한 문서를 찾는다. 사내 전용 프로젝트다.

| 목적 | 주소와 안내 |
|---|---|
| 로그인·가입·개선사항·현황판 | `/`, `/signup/` · [왼쪽 업무 메뉴와 개인 즐겨찾기](GEMINI_SPEC.MD#64-다중-사이트-네비게이션-navigation) |
| 툴 입출고·바코드·구 이력 | `/inventory/` · [작업 방법과 현장 점검](tool_inventory/TOOL_INVENTORY.MD) |
| 공용 기준정보·AS | `/master/`, `/admin/` · [업무 명세](GEMINI_SPEC.MD) |
| 납품·AS 검토 | `/delivery/` · [납품 검토본과 예시 거래](docs/operations/delivery_review.md) · [견적서·거래명세서 출력](docs/operations/delivery_review.md#견적서와-거래명세서-출력) · [발주서 발행과 입고](docs/operations/delivery_review.md#발주서-발행과-입고-확인) · [AS 처리와 재출력](docs/operations/as_review.md) |
| 완료 대장·세금계산서 확인·월마감 | `/delivery/closing/` · [사용 방법](docs/operations/closing.md) · [검토 진행 기록](docs/development/erp_progress.md) |
| 계정 승인·직접 생성·활동 기록 | `/sysadmin/` · 최고관리자 전용 |
| ERP 자료 분류·양식 확인 | [자료 전달과 검토](docs/operations/intake.md) · PC에서 로컬로 실행 |
| 라즈베리파이 운영 | [배포 전 설정과 복구](SERVER_DEPLOY_GUIDE.md) |

## 개발 준비

저장소 루트에서 Python 3.12 가상환경을 만든다. Windows는 `venv\Scripts\activate`, Linux는 `source venv/bin/activate`로 활성화한다.

```sh
python -m venv venv
```

활성화 후 다음을 실행한다.

```sh
python -m pip install -r requirements.txt
python -m pip check
python manage.py test --settings=as_project.isolated_settings
```

위 테스트는 메모리 SQLite에서 빈 DB부터 모든 마이그레이션을 적용한다. PostgreSQL 전용 재고·발행 확인 동시성 검사는 건너뛴다.

## 개발 DB로 실행

- 개발 전용 DB를 선택한다. Linux는 `DATABASE_URL`이 필요하고 Windows에서 미설정 시 `db.sqlite3`를 사용한다. 로컬 기본 접속 주소만 허용되며 고정 `SECRET_KEY`가 없으면 프로세스 재시작 때 다시 로그인해야 한다. 외부 서비스는 [서버 설정](SERVER_DEPLOY_GUIDE.md#2-서버-환경변수)을 먼저 적용한다.
- 새 DB와 기존 DB 모두 아래 순서로 준비한다. 기존 데이터가 있으면 먼저 백업하고 [기준정보 이전 순서와 예상 변경](SERVER_DEPLOY_GUIDE.md#3-검증과-전환)을 확인한다.
- PostgreSQL에서는 테스트 DB 생성 권한이 있는 개발 계정으로 `python manage.py test --keepdb`를 실행하면 동시 입고와 재고 잠금, 세금계산서 중복 확인 방지까지 검증한다. 업무 DB에서 테스트를 실행하지 않는다.

```sh
python manage.py check
python manage.py migrate --plan
python manage.py migrate --noinput
python manage.py migrate --check
python manage.py collectstatic --noinput
python manage.py runserver 127.0.0.1:8001
```

Windows에서는 준비 후 [run_local.bat](run_local.bat)로도 시작할 수 있다. 브라우저로 `http://127.0.0.1:8001/`에 접속한다. 기존 계정이 없는 개발 DB에 한해 `python manage.py createsuperuser`로 관리자를 생성한다.


## 브라우저 검사

개발용 가상환경에서 Playwright와 Chromium을 준비한다. 운영 서비스에는 설치할 필요가 없다. [오프라인 스캔 검사](scripts/tests/inventory_browser.py)는 로그인 복귀, 늦은 조회 응답, 연속 입력과 인쇄 필터를 검사한다. [저장 검사](scripts/tests/inventory_live.py)는 독립된 Django 테스트 DB와 임시 로컬 서버에서 입고·부분 출고를 브라우저로 저장한 뒤 한 건만 취소하고 수량을 대조한다. [업체별 단가 검사](scripts/tests/delivery_catalog_live.py)는 단가 등록부터 견적과 발주까지 검증한다. [납품 출력 검사](scripts/tests/delivery_print_live.py)는 두 문서의 미리보기·발행, 분할 납품과 월별 원본 대조를 확인한다. [발주서 검사](scripts/tests/order_issues_live.py)는 매입처별 분할 발주, 엑셀·PDF, 발송과 부분 입고를 확인한다. [완료 대장 검사](scripts/tests/closing_live.py)는 월마감 다운로드와 통합 확인·해제까지 검증한다. 운영 서버에 연결하지 않는다.

```sh
python -m pip install playwright
python -m playwright install chromium
python -m scripts.tests.intake_browser
python -m scripts.tests.inventory_browser
python manage.py test scripts.tests.inventory_live scripts.tests.delivery_catalog_live scripts.tests.delivery_print_live scripts.tests.order_issues_live scripts.tests.closing_live scripts.tests.workspace_live scripts.tests.navigation_live --settings=as_project.isolated_settings
```

[업무 이동 검사](scripts/tests/navigation_live.py)는 글꼴 지연 시 메뉴 줄바꿈, 본문 전환과 조회 이력, PC와 모바일 메뉴, 즐겨찾기와 입력 보호를 확인한다. [견적 복귀 검사](scripts/tests/workspace_live.py)는 단가 변경, 품목 누락과 동시 수정 시 원본 보존을 확인한다.

[폴더 집계 검사](scripts/tests/intake_browser.py)는 브라우저에서 가상 파일의 원본 보존, 공유 요약과 대량 집계를 확인한다. Windows 실행 파일과 실물 장비는 [현장 점검](tool_inventory/TOOL_INVENTORY.MD#현장-점검)을 따른다.
