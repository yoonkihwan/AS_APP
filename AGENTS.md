# AS_APP 작업 안내

작업 전 [개발 규칙](docs/development/conventions.md)과 [사내 사용 범위](docs/operations/usage.md)를 읽고, 아래에서 변경 대상에 해당하는 자료만 추가로 확인한다. 여러 업무에 걸치면 양쪽의 입력과 출력, 사용 권한을 함께 점검한다.

| 업무 | 우선 확인할 자료 | 실제 구현을 확인할 위치 |
|---|---|---|
| 프로젝트 소개와 실행 | [README](README.md) | [의존성](requirements.txt), [Windows 실행기](run_local.bat) |
| AS 접수·견적·상태·정산 | [업무 명세](GEMINI_SPEC.MD) | [티켓](as_app/tickets.py), [부품·단가](as_app/models.py), [관리 화면](as_app/admin_views/), [집계](as_app/dashboard.py), [PDF](as_app/utils/pdf_export.py) |
| 거래처·단가 그룹·브랜드·장비 | [업무 명세](GEMINI_SPEC.MD) | [공용 모델](master_data/models.py), [공용 관리 화면](master_data/admin_base.py), [브랜드·품목 선택](master_data/form_fields.py) |
| 재고·입출고·바코드 | [툴 상세 명세](tool_inventory/TOOL_INVENTORY.MD) | [재고 모델](tool_inventory/models.py), [관리 화면](tool_inventory/admin_views/), [저장·취소](tool_inventory/operations.py), [보고서](tool_inventory/reports/), [스캔 분기](tool_inventory/barcode.py), [할 일](tool_inventory/todo.py), [Windows 연동](scripts/barcode_agent.py) |
| 공통 화면 | [화면 이동과 성능](docs/development/conventions.md#화면-이동과-성능) | [공통 레이아웃](templates/workspace/layout.html), [본문 전환](as_app/static/as_app/js/work_navigation.js), [사이트별 메뉴](as_project/navigation.py), [관리 화면 공통 설정](as_project/admin_mixins.py), [공통 스캔 입력](as_app/static/as_app/js/scanner.js) |
| 업무 전환·즐겨찾기·현황판 | [공통 메뉴 명세](GEMINI_SPEC.MD#64-다중-사이트-네비게이션-navigation) | [업무별 접근 경로](as_project/workspace.py) · [공통 사이드바](templates/workspace/sidebar.html) · [메뉴 접기와 모바일 조작](as_app/static/as_app/js/sidebar.js) · [입력 보호](as_app/static/as_app/js/workspace.js) · [견적 복귀](delivery/static/delivery/quote_draft.js) · [즐겨찾기](as_project/favorites.py) · [업무 집계](as_project/portal_status.py) · [브라우저 검사](scripts/tests/navigation_live.py) |
| 포털·계정 | [업무 명세](GEMINI_SPEC.MD) | [진입 경로](as_project/urls.py), [권한](as_project/backends.py), [계정 관리](as_project/sysadmin.py), [근태 기록 보존](hr_app/models.py) |
| ERP 자료 준비·엑셀 검토 | [자료 전달과 검토](docs/operations/intake.md) | [폴더 집계](scripts/intake/folder_summary.html), [양식 구조 검사](scripts/intake/workbook_profile.py), [재고 대조](tool_inventory/management/commands/inventory_checkup.py) |
| 매출 견적·거래명세·매입 발주 분석 | [업무자료 분석과 확인 과제](docs/business/README.md) | 자료 검토 단계다. 담당자 설명, 문서에서 확인한 사실, 미확정 규칙을 구분한다. |
| 납품 관리 검토본 | [검토본 실행과 시나리오](docs/operations/delivery_review.md) | [전용 실행기](run_delivery_demo.py) · [메뉴와 권한](delivery/common.py) · [경로](delivery/urls.py) · [견적](delivery/quotes.py) · [매입](delivery/purchasing_service.py) · [납품](delivery/fulfillment.py) |
| 납품 견적서·거래명세서 발행 | [목록과 출력 방법](docs/operations/delivery_review.md#견적서와-거래명세서-출력) · [발행과 실제 전달 구분](docs/business/planning/workflow.md) | [목록](delivery/issue_lists.py) · [미리보기](delivery/previews.py) · [PDF](delivery/documents.py) · [출력](delivery/downloads.py) · [브라우저 검사](scripts/tests/delivery_print_live.py) |
| 매출 인쇄 양식·과거 품목 | [검토본 사용법과 자료 기준](docs/operations/delivery_review.md#과거-품목과-인쇄-양식) | [고정 영역 준비](scripts/intake/sales_stationery.py) · [견적서](as_app/utils/estimate_form.py) · [거래명세서](as_app/utils/statement_form.py) · [단가 선정](scripts/intake/catalog_selection.py) · [검토용 등록](scripts/intake/review_catalog.py) · [품목 연결](delivery/source_models.py) |
| 매입처별 발주서·입고 | [발주서 발행과 입고 확인](docs/operations/delivery_review.md#발주서-발행과-입고-확인) · [분할 발주 예시](docs/business/planning/examples.md) | [목록](delivery/order_issues.py) · [배정·입고](delivery/purchasing.py) · [수량 검증](delivery/purchasing_service.py) · [엑셀 원본](delivery/documents_excel.py) · [인쇄](delivery/order_paper.py) · [브라우저 검사](scripts/tests/order_issues_live.py) |
| 납품·AS 검토 진행과 문서 정정 | [진행 기록](docs/development/erp_progress.md) · [납품 정정](docs/operations/delivery_revisions.md) · [AS 검토](docs/operations/as_review.md) | [납품 문서 보관](delivery/revision_archive.py) · [납품 정정](delivery/revision_service.py) · [AS 문서](as_app/issuing.py) · [AS 변경 보호](as_app/admin_views/protection.py) |
| 완료 대장·세금계산서 확인·월마감 | [마감 사용 안내](docs/operations/closing.md) | [조회와 파일](delivery/closing.py) · [완료 기준](delivery/completed.py) · [견적·명세 연결과 월별 ZIP](delivery/closing_links.py) · [확인과 해제](delivery/billing.py) · [월마감 양식](delivery/closing_documents_common.py) · [브라우저 검사](scripts/tests/closing_live.py) |
| 납품관리와 AS 기획 | [논의 범위와 미확정 사항](docs/business/planning/README.md) | [업체·품목·단가](docs/business/planning/pricing.md) · [견적부터 납품까지](docs/business/planning/workflow.md) · [발주·입고·분할 납품 예시](docs/business/planning/examples.md). 검토본의 선택과 운영 정책을 구분한다. |
| 서버 운영·임시 접속 | [배포 안내](SERVER_DEPLOY_GUIDE.md), [터널 안내](CLOUDFLARE_TUNNEL_GUIDE.md) | 실제 운영 환경과 대상 DB를 먼저 구분한다. |

## 자료를 읽을 때

- 과거 설명과 현재 동작이 다른 곳이 있다. 업무 명세는 의도, 코드와 테스트는 현재 동작, 담당자 답변은 실사용 근거로 구분한다. 차이가 나면 근거를 기록하고 업무 정책이 바뀌는 결정은 확인한다.
- [AS 등록](as_app/admin.py)과 [재고 등록](tool_inventory/admin.py)은 관리자 사이트의 등록 순서와 기존 가져오기 경로를 유지한다. 화면별 동작은 각 앱의 `admin_views`에서 수정한다.
- 검증 명령은 [README](README.md#개발-준비)를 따른다. 입출고를 바꾸면 [등록](tool_inventory/test_registration.py), [수정 취소](tool_inventory/test_receipt_edit.py), [동시 입고](tool_inventory/test_receipt_concurrency.py), [바코드](tool_inventory/test_barcode.py), [브라우저](scripts/tests/inventory_browser.py)를 함께 확인한다.
- 사용하지 않는 기능을 정리할 때는 [정리 전 확인 절차](docs/development/conventions.md#정리-전-확인)를 따른다.
