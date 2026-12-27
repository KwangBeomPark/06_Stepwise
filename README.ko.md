*다른 언어로 읽기: [한국어](README.ko.md), [English](README.md), [Polski](README.pl.md) | 📖 **사용자 설명서**: [한국어 설명서](docs/manual/USER_MANUAL.ko.md) • [English Manual](docs/manual/USER_MANUAL.md) • [Instrukcja Polski](docs/manual/USER_MANUAL.pl.md)*

# 🛡️ Stepwise: 테이블 데이터 기반 단순 반복 전표·데이터 입력 자동화 도구

<p align="center">
  <img src="assets/images/stepwise-hero.png" width="950" alt="Stepwise - Windows 데이터 기반 매크로 자동화 도구">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Platform-Windows%2010%20%7C%2011-0078D6?logo=windows&logoColor=white" alt="Windows Platform">
  <img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/GUI-PySide6%20Qt-41CD52?logo=qt&logoColor=white" alt="PySide6">
  <img src="https://img.shields.io/badge/Vision-OpenCV-5C3EE8?logo=opencv&logoColor=white" alt="OpenCV">
  <img src="https://img.shields.io/badge/License-MIT-green.svg" alt="License MIT">
  <img src="https://img.shields.io/badge/Admin%20Rights-Not%20Required-brightgreen" alt="Non-Admin">
</p>

> **사내 ERP(SAP 등) 및 사내 웹 포털의 반복 데이터 입력을 안전하고 신뢰성 있게 자동화하는 데스크톱 도구**  
> 복잡한 코드나 관리자 권한(Admin) 없이, 엑셀 표를 연결하고 시각적으로 매크로를 구성하여 바로 업무에 적용할 수 있습니다.

---

## 💡 왜 Stepwise인가요? (Why Stepwise?)

사내 업무 현장에서는 대량의 전표, 송장, 마스터 데이터를 ERP(SAP GUI 등)나 웹 시스템에 하루에도 수백 건씩 손으로 입력해야 합니다.

- **API 부재 및 개발 비용**: 레거시 ERP에 일괄 업로드 인터페이스를 구축하려면 막대한 SI 비용과 보안 승인이 필요합니다.
- **기존 무차별 매크로의 위험성**: 일반적인 키보드/마우스 매크로는 네트워크 지연이나 팝업창 발생 시 화면을 확인하지 않고 맹목적으로 클릭하여 **데이터 오입력이나 중복 저장 사고**를 유발합니다.
- **설치 및 권한 장벽**: 상용 무거운 RPA 솔루션은 비싸고 복잡하며 사내 PC에서 관리자 권한(Admin)을 요구하여 실무자가 도입하기 어렵습니다.

**Stepwise**는 이러한 실무자의 고충을 직접 해결하기 위해 개발되었습니다. 엑셀/CSV 데이터의 열 변수를 기반으로 순차 입력하며, 실행 전후 컴퓨터 비전(OpenCV)으로 화면 상태를 정밀 확인하고, 조금이라도 이상이 생기면 **즉시 정지(Fail-Fast)** 하여 기업 데이터를 안전하게 보호합니다.

---

## 🛡️ Stepwise의 4대 핵심 기둥 (Core Pillars)

<p align="center">
  <img src="assets/images/stepwise-features.png" width="950" alt="Stepwise 자동화 엔진의 4대 핵심 기둥">
</p>

### 1. 3구역 명확한 워크플로우 (3-Section Pipeline)
매크로 흐름이 복잡하게 얽히지 않도록 직관적인 3단계 구조를 제공합니다:
- **Setup (초기화 1회)**: 대상 창 위치·크기 정렬(`window_set_bounds`), T-Code 입력, 초기 조회 화면 준비
- **Per Row (행별 반복)**: 엑셀/CSV 데이터의 각 행을 읽어 `{VendorCode}`, `{Amount}` 등의 변수를 순차 입력
- **Cleanup (마무리 1회)**: 작업 요약 기록 및 트랜잭션 창 닫기

### 2. Guard & Verify 시각 안전장치 (Computer Vision Safety)
- **Guard (사전 확인)**: 특정 입력 필드나 창이 정상적으로 열려 있는지 화면 템플릿 매칭으로 먼저 확인한 후 동작을 수행합니다.
- **Verify (사후 검증)**: 저장 버튼을 누른 후 "저장 완료" 토스트나 메시지가 화면에 떴는지 확인합니다.
- **다중 모니터 캡처 도우미**: `F8`(좌표 지정), `Ctrl+F8`(UI 요소 선택), `F9`(화면 일시정지 후 영역 캡처)에서 `Tab` 키로 보조 모니터까지 자유롭게 전환해 캡처할 수 있습니다.

### 3. 실패 즉시 중지 · 원본 보존 · 중복 입력 방지 (Fail-Fast & Resume Safety)
- 화면 이상이나 타임아웃 발생 시 **무분별한 재시도나 건너뛰기 없이 즉시 실행을 중단**합니다.
- 원본 엑셀/CSV 파일은 절대 변형하지 않으며, 실시간 결과 CSV·모든 모니터 실패 스크린샷(요약 창 썸네일 미리보기 포함)·안전한 Excel(`.xlsx`) 결과 내보내기를 제공합니다.
- 앱을 다시 켜거나 데이터를 재연결해도 결과 CSV의 **행 번호·데이터 해시**를 확인해 **이전 완료(`Done`) 행을 제외하고 이어서 실행할지** 먼저 물어 ERP 중복 입력을 막습니다.

### 4. 속도 조절·야간 예약·F12 비상 정지
- 실행 전 점검 창·예약 창에서 매크로 수정 없이 **Normal / Slow(+0.5s) / Very slow(+1.0s)** 속도를 고르고, **F11**로 일시정지/재개, **F12**로 즉시 비상 정지할 수 있습니다(GUI·CLI 모두 F12 등록 실패 시 안전 차단).
- **야간 무인 예약 실행기(Armed Mode · 완료 행 초기화 기본 해제)**, **화면 잠금 방지(Anti-Lock Jiggler)**, **실행 결과 웹훅 알림**으로 Cloud PC 야간 배치 실행을 지원합니다.

---

## ✨ 주요 편집 및 협업 기능 (v0.5.2)

- **편리한 워크플로우 편집**: 실행 취소/재실행(`Ctrl+Z` / `Ctrl+Y`), 다중 선택 드래그 정렬, 그룹 묶기/해제, 단계 검색·필터·일괄 펼침/접힘, `Space` 활성 전환, 속성·실패 이미지 썸네일 확대, 단일 스텝 즉시 테스트.
- **유연한 데이터 연결 & 도움말**: Excel 시트·머리글 행 및 CSV 인코딩·구분자 적용(불일치 시 기본값 재시도), 가로 스크롤 변수 칩, 행 상태 요약·필터, 매크로/도움말 메뉴(`F1` 단축키 안내·로컬/GitHub 매뉴얼 열기).
- **한/영 다국어 및 다크/라이트 테마**: UI 전체 실시간 언어 전환 및 의미 토큰 기반 다크/라이트 테마 지원.
- **안전한 공유 폴더 협업**: 크로스 프로세스 `.lock` 편집 잠금·하트비트, 읽기 전용 폴더의 `[읽기 전용]` 열기 및 `.swm` 다른 이름으로 저장 유도, 저장 전 외부 파일 변경 감지, `.swm` 단일 패키지 원자적 저장(기존 `.json` 열기·`Ctrl+S` 호환).
- **서명 검증 내장 자동 업데이트**: GitHub 릴리즈 비동기 확인 및 SHA-256·Windows Authenticode 디지털 서명 검증.

---

## 🖥️ 사용자 인터페이스 (Application UI)

<p align="center">
  <img src="assets/images/stepwise-app-ui.png" width="950" alt="Stepwise 사용자 인터페이스 - 직관적인 3구역 트리 및 고대비 엔터프라이즈 라이트 테마">
</p>

---

## 🚀 빠른 시작 (Quick Start)

### 1. 인스톨러로 간편 설치 (일반 사용자용)
사내 IT 관리자 권한 없이 일반 사용자 폴더(`%LOCALAPPDATA%\Programs\Stepwise`)에 설치됩니다.
- [GitHub Releases](https://github.com/KwangBeomPark/06_Stepwise/releases)에서 `App06_Stepwise_Setup_v<version>.exe` 설치 파일을 내려받아 실행합니다.
- 바탕화면 바로가기 또는 시작 메뉴에서 `Stepwise` 실행

### 2. 소스 코드에서 바로 실행 (개발자용)
```cmd
# 1. 저장소 클론 및 가상환경 설정
git clone https://github.com/KwangBeomPark/06_Stepwise.git
cd 06_Stepwise
python -m venv .venv
.venv\Scripts\activate

# 2. 의존 패키지 설치
pip install -r requirements.txt

# 3. 앱 실행
python -m stepwise
```
*(또는 루트 폴더의 [run_app.bat](run_app.bat)을 더블클릭하면 가상환경 감지 후 자동으로 실행됩니다.)*

---

## 🧪 품질 및 검증 현황 (v0.5.2)

Stepwise는 엔터프라이즈 환경에서의 무결성과 안정성을 보장하기 위해 자동 테스트·린트·배포 검증을 거칩니다.

| 검증 분야 | 검증 도구 | 검증 결과 | 상세 내용 |
| :--- | :--- | :---: | :--- |
| **단위/통합 테스트** | `pytest` | **399 / 399 통과** | 모델·스키마·패키지, Win32 입력/창/잠금, OpenCV 매칭, 러너, 완료 이력 복원, 다중 모니터 및 PySide6 UI |
| **코드 스타일 & 린트** | `ruff` | **0 Warnings, 0 Errors** | PEP 8 및 최신 Python 3.12+ 클린 코드 컨벤션 준수 |
| **Windows 스파이크** | Win32 API | **9대 항목 통과** | Per-Monitor DPI, SendInput, 가상화면 캡처, 세션 잠금 감지, F12 전역 핫키 |
| **패키징·서명 계약** | PyInstaller + Inno Setup | **3종 공식 산출물** | `App06_Stepwise_Setup_v<version>.exe` + `build-manifest.v<version>.json` + `SHA256SUMS.v<version>.txt` |

---

## 📂 프로젝트 구조

```text
06_Stepwise/
├── assets/
│   ├── icons/               # 앱 아이콘 (.ico / .png)
│   └── images/              # README 및 매뉴얼 시각 자료
├── docs/
│   ├── CODE_MAP.md          # 공개 아키텍처 및 모듈 계약 지도
│   ├── USER_DATA.md         # 사용자 설정 백업·검증 복원 기준
│   ├── manual/              # 사용자 매뉴얼 (KO / EN / PL)
│   ├── it-request.md        # 사내 IT 보안 승인용 화이트리스트 신청서
│   └── m0-report.md         # Windows 9대 환경 검증 기술 스파이크 보고서
├── installer/
│   ├── setup.iss            # 유일한 논어드민 Inno Setup 설치 정의
│   ├── stepwise.iss         # setup.iss를 포함하는 호환 진입점
│   └── stepwise.spec        # PyInstaller Onedir 빌드 최적화 스펙
├── scripts/
│   ├── build.ps1            # 격리된 unsigned 빌드 및 출처 기록 스크립트
│   ├── sign.ps1             # 대화형 스마트카드 서명 및 선택적 게시 스크립트
│   ├── release_helpers.ps1  # 산출물 검증 및 GitHub 드래프트 릴리즈 도우미
│   └── Manage-UserData.ps1  # UserSetting 백업 및 검증 복원 도구
├── src/stepwise/
│   ├── app.py / __main__.py # 앱 진입점, Per-Monitor V2 DPI 및 Qt 런타임
│   ├── cli.py               # 백그라운드/CLI 배치 러너 (.swm/.json + .xlsx/.csv)
│   ├── core/                # 모델, 액션 레지스트리, 도메인 예외, 스키마, .swm/.json 입출력, 변수 치환
│   ├── engine/              # 3구역 실행 러너, 액션 핸들러, 속도 조절, 사전점검, 결과 CSV 기록
│   ├── services/            # Win32 SendInput, 창/UIA, 다중 모니터 캡처, OpenCV 매칭, 잠금, 업데이터
│   └── ui/                  # PySide6 GUI (MainWindow + 컨트롤러, 동작 트리, 속성 빌더, 대화상자, 한/영, 테마)
├── tests/                   # pytest 단위/UI 테스트 및 PowerShell 배포·백업 검증
├── RELEASE_CHECKLIST.md     # 릴리즈 검증·서명 체크리스트
└── stepwise-dev-guide.md    # 초기 기술 설계 및 마일스톤 가이드
```

---

## 📦 백업·표준화·릴리즈

- **코드 지도·표준 기준**: [공개 코드 지도](docs/CODE_MAP.md)와 [6개 앱 공통 정비 기준](docs/SUITE_STANDARDIZATION.md)에서 모듈 책임과 공통 기준을 확인할 수 있습니다.
- **사용자 설정 백업**: [백업·검증 복원 안내](docs/USER_DATA.md)와 [백업 도구](scripts/Manage-UserData.ps1)는 `UserSetting` 전체를 기본으로 보존하며 `-SettingsOnly`는 기본 결과 폴더를 제외합니다. 사용자 지정 외부 매크로·결과 폴더 및 원본 Excel/CSV는 별도로 백업해야 합니다. 설정 저장 실패 시 창을 닫지 않고 원래 값과 저장 파일을 보존합니다([설정·구조·사용 문구 검수](docs/STANDARDIZATION_PHASE3_5_REVIEW.md)).
- **서명 배포 절차**: `scripts/build.ps1`은 공식 파일을 건드리지 않고 고유한 `build/unsigned` 빌드와 출처 정보를 만듭니다. 변경을 커밋하고 다시 빌드한 뒤 사용자 서명 세션에서 `scripts/sign.ps1 -BuildRoot <표시된 빌드 폴더> -CertificateThumbprint <서명 인증서 지문>`을 실행합니다. 앱 서명 후 `App06_Stepwise_Setup_v<version>.exe` 설치 파일 한 개와 `build-manifest.v<version>.json`, `SHA256SUMS.v<version>.txt`를 검증합니다(설치 별칭·포터블 ZIP 미생성). GitHub 게시는 별도 `-Publish`와 같은 커밋을 가리키는 원격 태그가 필요하며 기존 자산을 검증한 후 누락분만 올립니다. 자세한 내용은 [릴리스 체크리스트](RELEASE_CHECKLIST.md)를 참고하세요.

---

## 👨‍💼 개발 배경 (Project Background)

본 도구는 전문 소프트웨어 개발사 제품이 아닌, **실제 기업 현장에서 재무/운영 실무를 담당하는 실무자의 경험**을 바탕으로 설계되고 구현되었습니다.

현업에서 가장 번거롭고 실수하기 쉬운 데이터 입력 프로세스를 정확히 진단하여, 불필요한 기능은 과감히 배제하고 **"단순함, 신뢰성, 안전성(Safety-First)"** 에 집중하여 누구나 안심하고 사용할 수 있는 도구를 지향합니다.

---

## 📄 라이선스 (License)

본 프로젝트는 [MIT License](LICENSE)에 따라 자유롭게 사용, 수정, 배포할 수 있습니다.
