# 라즈베리파이 서버 반영 절차

**기존 서버에서 코드를 먼저 교체하면 DB 연결이나 로그인이 중단될 수 있다.** 아래 설정을 준비하고 기존 서비스와 분리된 환경에서 점검한 뒤 전환한다. 기존 서버가 이전 버전의 마이그레이션을 모두 적용했다면 입고일자 표시명을 맞추는 이력 한 건만 추가된다. 업무 테이블과 저장된 날짜는 그대로 유지된다.

## 1. 배포 전 확인

- 이전 운영 문서에는 `/home/cheng/AS_APP`, `as_app.service`, `https://cheng-1.com`이 기록되어 있다. 실제 서비스 경로, 서비스 계정, 직원 브라우저 주소와 Windows 실행 파일 옆 `agent_config.ini`의 `server_url`을 현장에서 대조한다. 중계 방식은 설치된 서버에서 확인한다.
- 현재 배포 버전과 설정을 안전한 곳에 기록하고 PostgreSQL 백업을 만든다. 분리된 DB로 복원해 현행 재고 수량, 구 이력 건수와 최근 입출고 건을 비교한다. 고객 정보가 든 DB나 인증정보를 저장소 또는 채팅에 올리지 않는다.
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

1. 분리된 릴리스 폴더와 가상환경에 검토한 버전을 준비한다. 먼저 복원한 테스트 DB에 연결한다. 설정이 적용된 해당 폴더에서 다음을 실행한다.

```sh
venv/bin/python -m pip install -r requirements.txt
venv/bin/python -m pip check
venv/bin/python manage.py check
venv/bin/python manage.py check --deploy
venv/bin/python manage.py showmigrations as_app master_data tool_inventory
venv/bin/python manage.py migrate --plan
```

2. 기존 버전의 전체 이력이 있는 복원본에서 계획에 `tool_inventory.0018_inventory_date_label`만 있는지 확인한다. 이미 적용했다면 계획이 비어 있어야 한다. 이 단계는 Django 모델의 표시명만 갱신한다. `sqlmigrate tool_inventory 0018`로 업무 테이블에 실행할 SQL이 없음을 확인할 수 있다.

   이번 버전은 새 DB에서 기준정보 이전에 실패하던 순서를 바로잡았다. 먼저 `as_app.0026`까지 테이블을 준비하고 `master_data.0001`에서 공용 모델을 정의한다. 이어서 `tool_inventory.0015`에서 재고 참조를 옮긴 후 `as_app.0027`에서 이전 모델 정의를 제거한다. 이미 모두 적용된 DB는 이 작업을 반복하지 않는다.

   **다른 변경이나 이력 불일치가 보이면 전환을 멈춘다.** 특히 기준정보 이전이 일부만 기록된 DB는 기존 버전의 적용 내역과 실제 테이블을 복원본에서 대조한다. `--fake`나 이력 수동 편집으로 건너뛰지 않는다.

3. 확인한 복원본에서 다음 명령을 실행한다. 외부 호스트 설정은 JS·CSS 파일 내용에 따라 주소를 만든다. 검증할 릴리스의 정적 파일을 같은 환경변수로 수집한다. `mark_legacy_data.py`와 데이터 가져오기 도구는 배포 과정에서 실행하지 않는다.

```sh
venv/bin/python manage.py inventory_checkup --json
venv/bin/python manage.py migrate --noinput
venv/bin/python manage.py migrate --check
venv/bin/python manage.py inventory_checkup --json
venv/bin/python manage.py collectstatic --noinput
```

4. 3단계에서 두 번 출력된 재고·출고·구 이력 수량을 대조한다. 점검 명령은 읽기 전용이며 거래처명과 시리얼을 출력하지 않는다. `현행 확인 필요` 항목이 있어도 종료 코드는 0이다. 같은 시점의 자료에서 집계가 달라지면 전환을 중지하고 원인을 조사한다. 수량 일치와 별개로 최근 거래를 직접 대조한다. [현장 스캔 점검](tool_inventory/TOOL_INVENTORY.MD#현장-점검)과 입출고 저장 시험은 분리된 DB에서 마친다.
5. 운영 서버의 변경 요청을 잠시 멈추고 최종 백업을 만든다. 준비한 릴리스 폴더에서 운영 설정과 대상 DB를 확인한다. 운영에서도 1~2단계의 검사와 계획 확인을 반복한다. 복원본과 동일한 계획일 때만 3단계를 적용하고 검증한 코드와 설정으로 서비스를 재시작한다.
6. 직원과 관리자 각각 로그인한다. 운영에서는 대시보드 재고, 구 이력, 최근 거래, 바코드 인쇄 미리보기와 스캔 후 화면 이동까지만 확인한다. 저장 없이 취소한다. 재고 수량과 기존 이력을 재확인한다.

## 4. 복구

접속, 로그인, 스캔 분기, 수량 중 하나라도 어긋나면 신규 입력을 멈춘다. 설정·중계 오류부터 확인하고 필요시 이전에 검증한 릴리스와 정적 파일로 되돌린다. 복구본도 교체한 인증정보를 읽고 외부 조회를 보호하는지 확인한다. 이전 암호나 공개된 설정을 그대로 복구하지 않는다. 이번 변경은 스키마를 바꾸지 않으므로 코드 복구 시 DB를 덮어쓰지 않는다. 저장장치 입출력 오류가 있으면 추가 쓰기를 중단하고 장치 상태와 백업부터 점검한다.
