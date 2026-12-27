# Stepwise 공개 코드 지도

Stepwise는 Excel/CSV 행을 화면의 클릭·입력·이미지 확인·창 정렬 단계에 연결하는 Windows 데스크톱 자동화 도구입니다.
SwiftDeck의 단축 명령·텍스트 확장과 별도 앱이며, 원본 데이터 파일을 수정하지 않습니다.

| 경로 | 역할·계약 |
| --- | --- |
| `src/stepwise/app.py`, `cli.py` | Qt 앱(Per-Monitor V2 DPI·AppUserModelID)·CLI 진입점. CLI의 `--results-dir` → 저장된 결과 폴더 → 앱 기본값 순. `.swm`/`.json` 매크로 및 `.xlsx`/`.csv` 데이터 지원 |
| `src/stepwise/core/` | UI·OS 입력 무의존 모델 계층. `models.py`(매크로·설정·`all_actions`), `action_registry.py`(단일 액션 명세), `errors.py`(도메인 예외), `schema.py`(타입·수치 범위 검증), `migration.py`, `variables.py`, `package.py`(`.swm` ZIP Zip-Slip 방어·`.json` 원자적 UTF-8 저장·재패키징), `app_paths.py`(설치/포터블 설정 위치·손상 원본 덮어쓰기 차단·원자 저장) |
| `src/stepwise/services/` | Windows 입력(`input_win.py`), 클립보드(`clipboard.py`), 다중 모니터/DPI 캡처·가상 화면 원점 및 RGB 검은 화면 판정(`screen.py`), OpenCV 템플릿 매칭·전체 모니터 사라짐 대기(`matcher.py`), 전역 핫키(`hotkeys.py`), 창 정렬(`window_win.py`), Win32 UI 요소 탐색(`uia_win.py`), 데이터 읽기/Excel 시트·내보내기(`data_source.py`), 크로스 프로세스 협업 잠금·하트비트(`lock.py`), 절전/잠금 방지(`power.py`, `jiggler.py`), 웹훅 알림(`notifier.py`), 야간 예약 진단(`schedule_diag.py`), 자동 업데이트(`updater.py`, `update_worker.py`) |
| `src/stepwise/engine/` | 행별 실행 루프·카운트다운 중단·전체 모니터 실패 스크린샷(`runner.py`), 디스패치 기반 액션 실행·Guard/Verify(`actions.py`), 중단 가능 대기·속도(`timing.py`), 실행 전 점검(`preflight.py`), 결과 CSV 즉시 기록·완료 이력 해시 분석(`results.py`), 예외 호환 재노출(`errors.py`) |
| `src/stepwise/ui/main_window.py` 및 컨트롤러 | 메인 프레임 조립(`main_window.py`)과 책임 분리 컨트롤러: 문서/잠금/Undo·`.swm` 저장·매크로별 행 상태 캐시(`macro_document_controller.py`, `macro_history.py`, `macro_properties_dialog.py`), 스텝 편집/캡처/여유 영역/테스트(`macro_edit_controller.py`), 실행/완료 행 복원 확인/스케줄러/웹훅 조율(`execution_coordinator.py`, `execution_helpers.py`), 비동기 UI 작업(`async_worker.py`), 다중 모니터 좌표 매핑(`display_utils.py`) |
| `src/stepwise/ui/` 패널·대화상자 | 매크로 라이브러리(`macro_library.py`), 3구역 동작 트리·필터·드래그 정렬·그룹화(`action_tree.py`), 속성 패널·타입별 빌더(`properties_panel.py`, `property_builders.py`), 이미지 썸네일·확대 미리보기(`image_preview.py`), 메뉴바·단축키 안내·정보·매뉴얼 폴백(`help_dialogs.py`), 데이터 미리보기·옵션·상태 필터(`data_panel.py`), 실행 전 점검(`preflight_dialog.py`), 플로팅 실행 패널(`run_panel.py`), 결과 요약(`run_summary.py`), 설정(`settings_dialog.py`), 야간 예약기(`scheduler_dialog.py`), 창 정렬(`window_align_dialog.py`, `window_presets.py`), 캡처/십자선 오버레이(`capture_overlay.py`, `screen_crosshair.py`), 업데이트(`update_dialog.py`) |
| `src/stepwise/ui/strings.py`, `theme.py` | 한국어·영어 1:1 키/플레이스홀더 다국어 문자열 및 다크/라이트 동적 테마 토큰·QSS 생성(`styles.qss` 제거됨) |
| `installer/setup.iss` | 유일한 설치 정의. 기존 AppId·경로·설정 보존, busy EXE 교체 차단, 인라인 `SignTool`·`SignedUninstaller=yes`·`SignToolRetryCount=0` 지원 |
| `installer/stepwise.iss` | 기존 호출을 유지하는 `setup.iss` include wrapper |
| `installer/stepwise.spec` | PyInstaller onedir 번들 정의(`src/stepwise` 전체 모듈 동기화) |
| `scripts/build.ps1` | unsigned 고유 build 폴더·테스트 및 빌드 출처 기록 |
| `scripts/sign.ps1`, `release_helpers.ps1` | 기존 동일 버전 `release/` 충돌 선차단, `Stepwise.exe`→Inno Setup 내부 `Setup.e32`/제거 프로그램·외부 설치 EXE 인라인 서명 및 래퍼 서명 검증 로그 확인, 버전별 장부로 기존 generic 장부 보호. staging→검증→새 공식 버전 추가. 게시 별도 opt-in, 과거 generic 단일 설치 계약은 검증 읽기 호환 |
| `tests/` | 사용자 설정 환경과 작업 디렉터리를 임시 폴더로 격리한 pytest(`conftest.py` 컨텍스트 격리)·PowerShell 실패주입 |

일반 설정은 실행 폴더의 쓰기 가능한 `UserSetting` 또는 `%LOCALAPPDATA%/Programs/Stepwise/UserSetting`에 있습니다.
기본 매크로·결과는 그 아래 `macros`·`results`입니다. 사용자 지정 외부 폴더와 원본 Excel/CSV는 별도 보존 범위입니다.
설정 UI의 결과 폴더 버튼은 실제 선택된 위치를 엽니다. 현재 별도 파일 로그 writer는 없으며 결과 CSV·실패 이미지가 진단 자료입니다.

[백업·검증 복원](USER_DATA.md), [공통 백업 도구](../scripts/Manage-UserData.ps1),
[3–5단계 검수](STANDARDIZATION_PHASE3_5_REVIEW.md), [공통 정비 기준](SUITE_STANDARDIZATION.md)을 함께 확인하세요.
로컬의 `AI_CODE_MAP.md`와 개인 작업 지침은 공개 추적 대상으로 추가하지 않습니다.
