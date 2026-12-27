# Stepwise 사용자 릴리즈 체크리스트

2026-12-27 **v0.5.2** 릴리즈 준비 기준. 공식 배포 계약은 설치 EXE `App06_Stepwise_Setup_v<version>.exe` 하나와 `build-manifest.v<version>.json`, `SHA256SUMS.v<version>.txt`의 **3개 공식 파일**입니다(설치 별칭·포터블 ZIP 미생성). 설치 AppId·`Stepwise.exe`·설치 폴더·`UserSetting`은 그대로 유지합니다.

## 현재 자동 검증 현황 (v0.5.2 로컬 커밋 기준)

- [x] 버전 일치 확인: `src/stepwise/__init__.py`, `pyproject.toml`, `installer/setup.iss` 모두 **`0.5.2`** (구버전 `0.5.1` 잔여 0건).
- [x] 패키징 명세 동기화: `installer/stepwise.spec`에 `src/stepwise` 전체 모듈(`help_dialogs`, `image_preview` 포함) 및 `USER_MANUAL.ko.md`/`USER_MANUAL.md` 번들 등록 완료, 미사용 `styles.qss` 제거 완료.
- [x] 정적 검사 및 자동 테스트 통과: `ruff check src tests` **0건 오류**, `pytest` **399 / 399 통과**, 전체 `.py`·`.spec`·`.gitattributes` `CRLF 0건`.
- [x] 실제 앱 기동 스모크(격리 프로필) 통과: 부팅·이미지 미리보기·데이터 옵션/필터·트리 필터·단축키/정보 대화상자·한/영 및 테마 전환, Qt 경고 0건.
- [x] 외부 교차 검수 완료: Wave 1 · Wave 2-A · Wave 2-B · Wave 3 단계별 `claude-opus-5-6` 읽기 전용 교차 검수 통과(및 다음 단계 로드맵 `gpt-6.2-sol` + `claude-opus-5-6` 3라운드 합의 반영).
- [ ] **남은 사용자 관문**: GitHub `main` 동기화 → clean 커밋 기반 unsigned 빌드 → 사용자 스마트카드 서명 → 실제 Windows 설치/업그레이드(보조 모니터·음수 좌표·데이터 재연결·도움말 메뉴 포함) 확인 → GitHub Releases 게시.

## 보존 범위 안내

기본 보존 대상: `release/`, `.venv/`, `installer/stepwise.iss`(호환 wrapper), `UserSetting/`, `macros/`, `results/` 및 사용자 지정 외부 매크로·결과·원본 Excel/CSV. `build/`, `dist/`, `.pytest_cache/`, `.ruff_cache/`는 언제든 재생성 가능한 로컬 작업 산출물입니다.

## 사용자 서명·설치·게시 작업

- [ ] 현재 소스/문서의 변경을 검토하고 clean 커밋을 확정한 뒤 `main`에 동기화합니다. 실제 서명 출처와 게시 태그의 커밋이 같아야 합니다.
- [ ] 앱·매크로·결과 작업을 종료하고 [자료 백업](docs/USER_DATA.md)의 전체 `UserSetting`을 백업·검증합니다. 외부 매크로·결과·Excel/CSV·이미지는 별도 보관합니다.
- [ ] 유효한 Microsoft SignTool·Inno Setup·의존성을 준비하고 SimplySign 로그인·PIN/OTP·인증서 선택은 사용자 직접 관리 세션에서 처리합니다.
- [ ] clean 커밋 상태에서 새 unsigned 빌드를 만들고 출력된 고유 경로를 기록합니다.

```powershell
.\scripts\build.ps1
$BuildRoot = 'C:\Dev\GitHub\06_Stepwise\build\unsigned\<실제 빌드 ID>'
.\scripts\sign.ps1 -BuildRoot $BuildRoot -CertificateThumbprint $env:STEPWISE_SIGNING_THUMBPRINT
```

- [ ] 앱 내부 `Stepwise.exe`, Inno Setup 내부 `Setup.e32`(임시 설치 파일·`unins000.exe`), 외부 설치 EXE의 실제 서명·지문·게시자·타임스탬프와 빌드 출처·manifest·checksum·파일 크기/SHA-256을 확인합니다.
- [ ] 실제 Windows 환경(Smart App Control 활성 PC 포함)에서 설치 → 앱 실행 → 제거를 수행해 `Microsoft-Windows-CodeIntegrity/Operational` 이벤트 `3077` 신규 **0건** 및 설치 폴더 `unins000.exe` 서명 `Valid`를 확인하고, 구버전 실행 중 종료/차단·매크로 실행/중단/결과 경로·다중 모니터 DPI/포커스/키보드 입력·제거 후 `UserSetting`/외부 자료 보존을 확인합니다. (`pytest` 자동 테스트는 실제 서명·설치·SAC·물리 다중 모니터 환경을 대체하지 않습니다.)
- [ ] 아래 helper 검증이 반환한 3개 파일만 게시합니다.

```powershell
$Version = '0.5.2'
$Commit = (git rev-parse HEAD).Trim()
$Thumbprint = $env:STEPWISE_SIGNING_THUMBPRINT
. .\scripts\release_helpers.ps1
$ReleaseRoot = (Resolve-Path .\release).Path
$Names = @(Assert-ReleaseArtifacts $ReleaseRoot $Version $Commit $Thumbprint)
```

- [ ] 원격 `v<version>` 태그가 같은 승인 커밋인지 확인한 뒤 아래 명시 draft 절차로 이미 설치 시험을 마친 `release\` 3개 파일을 게시합니다(재서명하지 않습니다). 같은 태그의 기존 릴리스가 있으면 중단해 비교하며 기존 태그/자산을 이동·삭제·덮어쓰지 않습니다.

```powershell
$Repo = 'KwangBeomPark/06_Stepwise'
$ErrorActionPreference = 'Stop'
$Origin = (git remote get-url origin).Trim()
if ($LASTEXITCODE -ne 0 -or $Origin -notin @("https://github.com/$Repo.git", "git@github.com:$Repo.git")) { throw 'Unexpected origin repository.' }
$Status = @(git status --porcelain)
if ($LASTEXITCODE -ne 0 -or $Status.Count) { throw 'Use the approved clean source.' }
$Branch = (git branch --show-current).Trim()
if ($LASTEXITCODE -ne 0 -or $Branch -ne 'main') { throw 'Use the approved main branch.' }
$CurrentCommit = (git rev-parse HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or $CurrentCommit -ne $Commit) { throw 'Source commit changed after local verification.' }
$Names = @(Assert-ReleaseArtifacts $ReleaseRoot $Version $Commit $Thumbprint)
$Tag = "v$Version"
$RemoteRef = gh api "repos/$Repo/git/ref/tags/$Tag" | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw 'Prepare the reviewed remote tag first; do not move an old tag.' }
$Object = $RemoteRef.object
while ($Object.type -eq 'tag') {
  $TagObject = gh api "repos/$Repo/git/tags/$($Object.sha)" | ConvertFrom-Json
  if ($LASTEXITCODE -ne 0) { throw 'Cannot resolve annotated remote tag.' }
  $Object = $TagObject.object
}
if ($Object.type -ne 'commit' -or $Object.sha -ne $Commit) { throw 'Remote tag differs from the signed source commit.' }
$Files = @(
  "release\App06_Stepwise_Setup_v$Version.exe",
  "release\build-manifest.v$Version.json",
  "release\SHA256SUMS.v$Version.txt"
)
gh release create $Tag @Files --repo $Repo --verify-tag --draft --title "Stepwise $Tag" --generate-notes
if ($LASTEXITCODE -ne 0) { throw 'Draft creation failed; existing assets were not overwritten.' }

$DownloadRoot = Join-Path $PWD ('build\remote-check-' + [guid]::NewGuid().ToString('N'))
gh release download $Tag --repo $Repo --dir $DownloadRoot
if ($LASTEXITCODE -ne 0) { throw 'Cannot download the draft.' }
$ExpectedNames = @($Files | ForEach-Object { Split-Path -Leaf $_ })
if (@(Compare-Object ($ExpectedNames | Sort-Object) (@(Get-ChildItem -LiteralPath $DownloadRoot -File).Name | Sort-Object)).Count) { throw 'Unexpected remote asset set.' }
foreach ($File in $Files) {
  if ((Get-FileHash -LiteralPath $File).Hash -ne (Get-FileHash -LiteralPath (Join-Path $DownloadRoot (Split-Path -Leaf $File))).Hash) { throw 'Remote bytes differ from the verified local set.' }
}
Assert-ReleaseArtifacts $DownloadRoot $Version $Commit $Thumbprint
# 실제 Windows 설치·제거 합격과 사용자 최종 검토 후 공개
gh release edit $Tag --repo $Repo --draft=false --verify-tag --latest
if ($LASTEXITCODE -ne 0) { throw 'Publication failed; do not report completion.' }
```

- [ ] 공개 후 새 빈 폴더에 다운로드해 이름·개수·크기·SHA-256·서명을 확인합니다. 기존 태그/자산을 지우거나 `--clobber`로 덮어쓰지 않습니다.

참고 문서: [설치 합격표](docs/INSTALL_UPGRADE_ACCEPTANCE.md) · [서명 문제 해결](docs/SIGNING_TROUBLESHOOTING.md) · [공개 코드 지도](docs/CODE_MAP.md) · [과거 릴리즈 감사 기록](RELEASE_AUDIT.md)
