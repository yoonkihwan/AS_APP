# 라즈베리파이 서버 반영 절차

**이 버전은 AS와 납품의 DB 구조를 변경한다.** GitHub에 올린 뒤에도 회사 서버는 별도 승인을 받은 시점에만 전환한다. 기본 검토용 문서는 가상 공급자 정보를 쓴다. 실제 거래를 등록하거나 고객사·매입처에 발송하지 않는다. 세금계산서는 외부 발행 여부만 기록한다.

## 1. 배포 전 확인

- 이전 운영 문서에는 `/home/cheng/AS_APP`, `as_app.service`, `https://cheng-1.com`이 기록되어 있다. 실제 서비스 경로, 서비스 계정, 직원 브라우저 주소와 Windows 실행 파일 옆 `agent_config.ini`의 `server_url`을 현장에서 대조한다. 중계 방식은 설치된 서버에서 확인한다.
- 현행 버전과 배포 후보의 커밋 ID, 서비스 설정과 정적 파일 위치를 기록한다. 실제 라즈베리파이의 Python 버전, 가상환경, 잔여 공간을 확인한다. 새 문서 원본(PDF·엑셀)도 PostgreSQL에 누적된다.
- 저장소 밖의 접근 제한 경로에 `pg_dump -Fc`로 PostgreSQL 백업을 만든다. 격리된 **빈 DB**에 `pg_restore --exit-on-error`로 복원해 현행 재고 수량, 구 이력 건수와 최근 입출고 건을 비교한다. PostgreSQL 명령은 Django의 `DATABASE_URL`을 자동으로 읽지 않으므로 백업 원본과 복원 대상의 호스트·포트·DB명을 각각 확인한다. 고객 정보가 든 DB나 인증정보를 저장소 또는 채팅에 올리지 않는다.
- 과거 Git 이력에 포함된 관리자 암호, DB 암호, Django 서명 키는 노출된 값으로 취급한다. 관리자 암호를 즉시 교체하고 계정·승격 기록을 점검한다. DB 접속 정보는 전환 시점에 교체하고 기존 인증정보를 폐기한다. 다른 서비스가 같은 DB 계정을 쓰는지도 확인한다. 서명 키는 새로 생성해 고정한다. 키 교체 후 사용자는 다시 로그인한다.
- 폐기된 `/inventory/barcode-manage/`, `/inventory/barcode-api/inbound/`, `/inventory/barcode-api/outbound/`, `/hr/` 요청이 운영 로그에 남아 있는지 확인한다. 외부 프로그램의 실제 호출이 있으면 전환 전에 등록 폼으로의 이행 여부를 확인한다. 로그에 담긴 시리얼과 사용자 정보는 공유하지 않는다.

## 2. 서버 환경변수

서비스와 관리 명령을 실행하는 셸에서 같은 값을 읽게 한다. 프로젝트 폴더에 `.env`를 만들기만 해서는 적용되지 않는다. 예를 들어 systemd에서는 저장소 밖의 접근 제한 파일을 `[Service]`의 `EnvironmentFile=/etc/as_app/server.env`로 지정한다. 서비스 파일을 변경하면 `systemctl daemon-reload`가 필요하다. 실제 값을 명령행 인자, 캡처, Git에 남기지 않는다.

| 항목 | 설정 방법 |
|---|---|
| `DATABASE_URL` | 기존 PostgreSQL의 호스트, 포트, 계정, DB 이름을 확인한다. 형식은 `postgresql://USER:PASSWORD@HOST:PORT/DBNAME`이며 사용자명·암호의 특수 문자는 URL 인코딩한다. Linux에서 누락되면 시작이 중단된다. |
| `SECRET_KEY` | 안전한 난수로 새 키를 한 번 생성해 보관한다. 50자 이상이며 모든 프로세스에서 동일해야 한다. 과거 키는 재사용하지 않는다. |
| `DEBUG` | `False` |
| `ALLOWED_HOSTS` | 실제 접속 호스트만 쉼표로 구분한다. 예시는 `erp.example.org,127.0.0.1`이다. 스킴, 포트, 와일드카드는 제외한다. |
| `CSRF_TRUSTED_ORIGINS` | 신뢰하는 외부 출처가 필요하면 `https://erp.example.org`처럼 스킴과 필요한 포트만 쓴다. 경로와 끝의 슬래시는 제외한다. |

외부 호스트를 설정하면 로그인 쿠키와 CSRF 쿠키는 HTTPS에서만 전송된다. 기존에 HTTP로 직접 접속하는 PC가 있다면 HTTPS 주소부터 준비한다. 운영용 키는 서버의 비공개 셸에서 다음 명령으로 만들 수 있다. 출력은 비밀 저장소에만 보관한다.

```sh
venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(64))'
```

### HTTPS 중계

- 외부 HTTP 요청은 중계 서버 또는 Django 한 곳에서 HTTPS로 전환한다. 중계 서버가 외부에서 보낸 `X-Forwarded-Proto`를 제거하고 정확한 값을 다시 설정하며 앱 직접 접속을 차단하는 경우에만 `TRUST_PROXY_HTTPS=True`를 사용한다.
- Django에서 직접 전환하려면 HTTPS 인식 여부를 확인한 뒤 `SECURE_SSL_REDIRECT=True`를 적용한다. 중계 서버에서 이미 전환하면 Django의 리디렉션은 꺼 둘 수 있다. 로그인 후 같은 주소가 반복되면 전달 헤더와 전환 위치를 확인한다.
- `SECURE_HSTS_SECONDS`는 기본 0이다. 인증서와 전체 접속 경로를 확인한 후 짧은 시간부터 적용한다. 모든 하위 도메인의 HTTPS와 장기 운영이 확인되기 전까지 `SECURE_HSTS_INCLUDE_SUBDOMAINS`와 `SECURE_HSTS_PRELOAD`는 기본값인 `False`를 유지한다. 두 번째 설정은 사전 등록 의사를 나타내는 헤더만 추가한다. `check --deploy`의 관련 경고는 중계 구성과 함께 검토한다.

## 3. 검증과 전환

1. 분리된 릴리스 폴더와 가상환경에 검토한 커밋을 준비한다. 서비스 계정으로 실행하고 `DATABASE_URL`이 복원한 테스트 DB를 가리키는지 먼저 확인한다.

   ```sh
   venv/bin/python -m pip install -r requirements.txt
   venv/bin/python -m pip check
   venv/bin/python -m scripts.tests.release_upgrade
   venv/bin/python manage.py check
   venv/bin/python manage.py check --deploy
   venv/bin/python manage.py showmigrations as_app master_data tool_inventory delivery
   venv/bin/python manage.py migrate --plan
   ```

   [이관 모의 검사](scripts/tests/release_upgrade.py)는 메모리 SQLite와 임시 정적 파일 경로에서만 실행된다. 가상 AS·재고의 이관, 납품 권한 부여·회수에 따른 발주서와 즐겨찾기 접근, HTTPS 요청에 대한 정적 파일 응답을 확인한다. 운영 PostgreSQL 복원본 검증과 실제 중계·스캐너 점검은 별도로 진행한다.

2. [사내 사용 범위](docs/operations/usage.md)의 기준 커밋 `297898d`에 해당하는 스키마에서 이관하는 경우 아래 열한 건을 예상한다. 일부가 적용된 서버라면 미적용 건만 남아야 한다. 공통 메뉴 버전 `5aba220`까지 이관했다면 `delivery.0005`부터 `0008`까지 네 건이 추가된다.

   | 대상 | 변경과 점검 사항 |
   |---|---|
   | `as_app.0036` | AS 문서와 PDF 원본 보관, 무상 여부와 부품 수량 추가. 기존 이력은 무상 표시 해제와 수량 1로 시작한다. 기존 출고·청구액·세금계산서 표시와 적용 단가를 대조한다. |
   | `as_app.0037` | 직원별 즐겨찾기 테이블을 빈 상태로 추가한다. 다른 기기에서도 같은 계정으로 등록한 메뉴만 보이고, 납품 권한을 회수하면 해당 메뉴가 숨겨지는지 확인한다. |
   | `delivery.0001` ~ `0004` | 거래처별 단가·견적·매입처별 발주·입고·거래명세, 발행본과 취소 이력, 납품·AS 통합 확인과 입고 정정 추가. 예시 거래를 자동 등록하지 않는다. |
   | `delivery.0005` ~ `0008` | 판매단가·견적의 네고 전 단가, 매입처·매출처와 단가 미확정 품목의 연결, 납품기일 문구를 추가한다. 기존 거래의 단가와 보관 PDF는 수정하지 않는다. |
   | `tool_inventory.0018` | 입고일자 표시명만 갱신한다. 기존 날짜와 업무 테이블은 유지한다. |

   이번 버전은 새 DB에서 기준정보 이전에 실패하던 순서를 바로잡았다. 먼저 `as_app.0026`까지 테이블을 준비하고 `master_data.0001`에서 공용 모델을 정의한다. 이어서 `tool_inventory.0015`에서 재고 참조를 옮긴 후 `as_app.0027`에서 이전 모델 정의를 제거한다. 이미 모두 적용된 DB는 이 작업을 반복하지 않는다.

   **다른 변경이나 이력 불일치가 보이면 전환을 멈춘다.** 특히 기준정보 이전이 일부만 기록된 DB는 기존 버전의 적용 내역과 실제 테이블을 복원본에서 대조한다. `--fake`나 이력 수동 편집으로 건너뛰지 않는다.

3. 확인한 복원본에서 다음 명령을 실행한다. 외부 호스트 설정은 JS·CSS 파일 내용에 따라 주소를 만든다. 검증할 릴리스 전용 `staticfiles/`에 같은 환경변수로 수집한다. 기존 서비스의 정적 파일을 덮어쓰지 않는다. 검토용 실행기, 예시 거래 생성기, `mark_legacy_data.py`와 데이터 가져오기 도구는 배포 과정에서 실행하지 않는다.

   ```sh
   venv/bin/python manage.py inventory_checkup --json
   venv/bin/python manage.py migrate --noinput
   venv/bin/python manage.py migrate --check
   venv/bin/python manage.py inventory_checkup --json
   venv/bin/python manage.py collectstatic --noinput
   ```

4. 3단계에서 두 번 출력된 재고·출고·구 이력 수량을 대조한다. 점검 명령은 읽기 전용이며 거래처명과 시리얼을 출력하지 않는다. `현행 확인 필요` 항목이 있어도 종료 코드는 0이다. 같은 시점의 자료에서 집계가 달라지면 전환을 중지하고 원인을 조사한다. 수량 일치와 별개로 최근 거래를 직접 대조한다. [현장 스캔 점검](tool_inventory/TOOL_INVENTORY.MD#현장-점검)과 입출고 저장 시험은 분리된 DB에서 마친다.
5. 아래 권한 점검을 복원본에서 마친다. [가상 거래 검토](docs/operations/delivery_review.md)는 별도 검토 DB에서 진행한다. 한 견적에서 매입처 두 곳으로 나눈 발주서의 매입처·금액 표시, 부분 입고와 입고 완료, 납품 가능량을 대조한다. 견적서·거래명세서 PDF의 한글과 발주서 엑셀을 확인한다.
6. 승인된 작업 시간에 운영 서비스와 DB에 쓰는 작업을 중단하고 최종 백업을 만든다. 준비한 릴리스에서 운영 설정과 대상 DB를 확인한다. 운영에서도 `check`, `check --deploy`, `showmigrations`, `migrate --plan`을 반복한다. 복원본과 동일한 계획일 때만 3단계를 적용하고 검증한 코드와 설정으로 서비스를 재시작한다.
7. 일반 접속을 열기 전 직원과 관리자 각각 로그인한다. 운영에서는 재고·구 이력·최근 거래, 바코드 인쇄 미리보기와 스캔 후 화면 이동을 확인하고 저장 없이 취소한다. 승인된 담당자와 일반 직원의 메뉴 접근, JS·CSS 응답과 이관 전후 집계를 재확인한다.

### 납품 담당자 권한 부여와 회수

`delivery.use_delivery`는 발주서 외에 매입단가·견적·거래명세·완료 대장과 월마감까지 허용한다. 승인된 소수의 활성 직원에게만 부여한다. 최고관리자는 이미 접근할 수 있다. 직원 가입 승인만으로 납품 권한이 생기지 않는다. 계정 관리 화면은 개별 권한 변경을 지원하지 않는다.

이관 후 권한이 있는 서버 관리자가 대상 DB를 대조한 뒤 `venv/bin/python manage.py shell -i python`을 직원 한 명마다 새로 연다. 다음 명령을 한 줄씩 실행하고 ID 입력 시 대상 직원의 로그인 ID를 입력한다. 변경 대상과 작업자, 승인 및 처리 시각을 별도 기록한다.

```python
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission

users = get_user_model().objects
worker = users.get(username=input("직원 로그인 ID ").strip(), is_active=True, is_staff=True, is_superuser=False)
permission = Permission.objects.get(content_type__app_label="delivery", codename="use_delivery")
print(worker.pk, worker.username, worker.has_perm("delivery.use_delivery"))
```

대상 계정을 확인한 뒤 **해당 작업 한 줄만** 실행한다.

| 작업 | 명령 |
|---|---|
| 부여 | `worker.user_permissions.add(permission)` |
| 회수 | `worker.user_permissions.remove(permission)` |

캐시된 결과를 피하려면 `users.get(pk=worker.pk).has_perm("delivery.use_delivery")`로 다시 조회한다. 부여 후 `True`, 회수 후 `False`여야 한다. 회수 후에도 허용되면 그룹에서 상속한 권한을 확인한다. 다른 직원의 권한을 일괄 변경하지 않는다.

직원이 다시 로그인해 납품 관리의 발주서 메뉴와 `/delivery/documents/orders/` 직접 접근을 확인한다. 부여한 직원은 목록을 볼 수 있고 일반 직원과 회수한 직원은 직접 접근할 때 403이 반환되어야 한다. 양쪽 모두 기존 툴 입출고는 계속 사용할 수 있어야 한다.

## 4. 복구

접속, 로그인, 스캔 분기, 권한, 수량 중 하나라도 어긋나면 신규 입력을 중단한다. 설정·중계 오류부터 확인한다. 저장장치 입출력 오류가 있으면 장치 상태와 백업부터 점검한다.

- 이관 전이라면 기존 릴리스와 정적 파일을 다시 사용한다. 교체한 인증정보와 외부 조회 보호 설정은 유지한다.
- **이관 도중 또는 이후에는 코드만 되돌리지 않는다.** 이전 코드가 새 AS 필수 필드를 채우지 못할 수 있다. 이관 이력과 실패 지점을 보존하고 복제본에서 수정 후 재시도를 우선 검토한다. 무조건적인 역이관은 보관 문서와 거래 이력을 잃을 수 있다.
- 이전 버전으로 복구해야 한다면 전환 직전 백업을 별도 빈 DB에 복원하고 해당 시점의 코드·정적 파일로 검증한다. 전환 후 입력이 있으면 현 DB도 보존하고 새 입출고, 발행·취소 문서와 마감 기록을 대조해 누락·중복 처리 방안을 승인받는다. 확인된 DB로 연결을 전환한 뒤 로그인·재고·스캔 검사를 반복하고 접속을 재개한다.

## 비공개 검토 양식

공급자 정보와 직인 사용을 승인받은 환경에서만 설정한다. [고정 영역 준비 도구](scripts/intake/sales_stationery.py)는 별도 검토 PC에서 PyMuPDF가 필요하다. 인수 순서는 6열 24행 견적 PDF, 순번 1~20의 거래명세 PDF, 새 비공개 폴더다. `python -m scripts.intake.sales_stationery`로 실행한다. 별도의 23행 수리 견적 양식이 있으면 `--repair` 뒤에 해당 PDF를 지정한다. 원본은 읽기만 하고 공급자 블록과 제목·열 이름만 고해상도로 저장한다. 수신자·금액 등 이전 거래 내용이 없는지 확인한 후 `AS_APP_SALES_FORM_DIR`에 해당 폴더의 절대 경로를 설정한다. 웹 공개 폴더와 저장소에는 복사하지 않는다. 경로를 설정한 후 파일이 누락되면 출력이 중단된다.

검토용 실제 단가는 [등록 함수](scripts/intake/review_catalog.py)가 검증된 근거 행을 받은 경우에만 별도 SQLite에 등록한다. 등록 전에 검토 DB를 백업하고, 이후 기존 거래·증빙과 [단가 기준](docs/operations/delivery_review.md#과거-품목과-인쇄-양식)을 대조한다. 자료·인쇄 양식을 자동 이전하는 과정은 마이그레이션에 포함되지 않는다.
