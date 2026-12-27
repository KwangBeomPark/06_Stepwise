*Read this in other languages: [English](README.md), [한국어](README.ko.md), [Polski](README.pl.md) | 📖 **User Manual**: [English Manual](docs/manual/USER_MANUAL.md) • [Instrukcja Polski](docs/manual/USER_MANUAL.pl.md) • [한국어 설명서](docs/manual/USER_MANUAL.ko.md)*

# 🛡️ Stepwise: Data-Driven Table-to-Screen Automation for Repetitive Operational Tasks

<p align="center">
  <img src="assets/images/stepwise-hero.png" width="950" alt="Stepwise - Windows Data-Driven Macro Automation Tool">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Platform-Windows%2010%20%7C%2011-0078D6?logo=windows&logoColor=white" alt="Windows Platform">
  <img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/GUI-PySide6%20Qt-41CD52?logo=qt&logoColor=white" alt="PySide6">
  <img src="https://img.shields.io/badge/Vision-OpenCV-5C3EE8?logo=opencv&logoColor=white" alt="OpenCV">
  <img src="https://img.shields.io/badge/License-MIT-green.svg" alt="License MIT">
  <img src="https://img.shields.io/badge/Admin%20Rights-Not%20Required-brightgreen" alt="Non-Admin">
</p>

> **Reliable, data-driven desktop automation for enterprise legacy ERPs (SAP GUI) and internal web portals.**  
> Seamlessly iterate through Excel/CSV tables, confirm screen states via computer vision, and execute safe workflows without code or administrative privileges.

---

## 💡 Why Stepwise?

In enterprise environments, operational teams manually key in hundreds of journal entries, invoices, and master records daily into legacy ERPs or locked-down corporate portals.

- **Lack of APIs & High Development Costs**: Establishing batch interfaces or custom APIs for legacy systems often requires exorbitant SI budgets and lengthy security clearance cycles.
- **Dangers of Blind Macro Tools**: Standard auto-clickers execute blindly without verifying screen status, causing catastrophic duplicate transactions, missed fields, or erroneous data entries whenever the network lags.
- **Privilege & Deployment Barriers**: Heavy RPA solutions are expensive, convoluted, and demand IT Administrator rights that typical office workers do not possess.

**Stepwise** was created by business practitioners to bridge this exact operational gap. By binding column values directly to variables (`{VendorCode}`, `{Amount}`), validating visual conditions with OpenCV template matching, and adhering to an uncompromising **Fail-Fast Safety Principle**, Stepwise delivers dependable, enterprise-grade automation straight into the hands of business users.

---

## 🛡️ 4 Core Pillars of Stepwise

<p align="center">
  <img src="assets/images/stepwise-features.png" width="950" alt="Stepwise Automation Engine: 4 Core Pillars">
</p>

### 1. 3-Section Pipeline (Setup / Per Row / Cleanup)
Workflows are structured into an intuitive, sequential 3-part hierarchy:
- **Setup (1x Init)**: Align target windows (`window_set_bounds`), enter T-Codes, and prepare target screens.
- **Per Row (Loop)**: Automatically iterate over each row of an Excel/CSV file, substituting `{Variables}` into form inputs and click targets.
- **Cleanup (1x Teardown)**: Finalize batch reports, save session state, and cleanly close windows.

### 2. Guard & Verify Image Safety (Computer Vision Validation)
- **Guard (Pre-action Check)**: Verifies that prerequisite dialogs or elements are visible before attempting input.
- **Verify (Post-action Check)**: Validates that expected completion banners or confirmation dialogs have appeared.
- **Multi-Monitor Capture Helpers**: Press `F8` to pick coordinates, `Ctrl+F8` for UI Element Selectors, or `F9` to freeze the display and drag-capture template areas (`Tab` switches monitors on multi-monitor / mixed-DPI setups).

### 3. Fail-Fast, Non-Destructive Results & Duplicate Prevention
- If an unexpected screen or timeout occurs, Stepwise **halts immediately** rather than guessing or double-clicking.
- Source data files (`.xlsx`, `.csv`) are **never modified or corrupted**.
- Real-time row-by-row CSV logs, all-monitor failure diagnostic screenshots (with inline zoom preview), and safe Excel (`.xlsx`) exports protect every run.
- After restarting or reloading data, Stepwise checks row numbers and hashes in the results CSV and prompts to **exclude matching previously completed (`Done`) rows** before launching or scheduling.

### 4. Smart Speed Control, Scheduling & F12 Emergency Stop
- Pick **Normal / Slow (+0.5s) / Very Slow (+1.0s)** in Preflight or Scheduler, pause/resume via **F11**, or halt immediately via **F12** (both GUI and CLI refuse to run if F12 registration fails).
- **Night-Shift Scheduler (Armed Mode, reset-completed OFF by default)** with **Anti-Lock Jiggler** and **Webhook Notifications** supports unattended Cloud PC runs.

---

## ✨ Key Editing & Collaboration Features (v0.5.2)

- **Rich Visual Editor**: Undo/Redo (`Ctrl+Z` / `Ctrl+Y`), multi-select Drag-and-Drop reordering, Group/Ungroup, inline search & tree filters, Expand/Collapse All, `Space` enable/disable toggle, clickable image/failure thumbnails, and live single-step testing.
- **Data Options & Help Menus**: Excel sheet/header-row & CSV encoding/delimiter controls with Apply (and default fallback prompt), horizontally scrollable variable chips, row status summary/filter, Macro menu (`Save As Ctrl+Shift+S`, Import/Export), and Help menu (`F1` shortcuts, bundled/GitHub manual).
- **Bilingual UI & Adaptive Themes**: Full Korean / English switching and Dark / Light themes with semantic color tokens.
- **Safe Team Collaboration**: Cross-process `.lock` file coordination with session heartbeat, read-only fallback on read-only network shares, external-modification detection before save, and atomic `.swm` package saves (existing `.json` open & `Ctrl+S` preserved).
- **Built-in Verified Updates**: Non-blocking GitHub release checks with SHA-256 checksum and Windows Authenticode signature verification.

---

## 🖥️ Application UI Preview

<p align="center">
  <img src="assets/images/stepwise-app-ui.png" width="950" alt="Stepwise Application UI - High-Contrast Enterprise Light Theme with 3-Section Action Pipeline">
</p>

---

## 🚀 Quick Start

### 1. Install via User Installer (For General Users)
Installs cleanly into user space (`%LOCALAPPDATA%\Programs\Stepwise`) without requiring IT administrator rights.
- Download `App06_Stepwise_Setup_v<version>.exe` from [GitHub Releases](https://github.com/KwangBeomPark/06_Stepwise/releases).
- Launch `Stepwise` directly from your Desktop shortcut or Start Menu.

### 2. Run from Source (For Developers)
```cmd
# 1. Clone repository & configure virtual environment
git clone https://github.com/KwangBeomPark/06_Stepwise.git
cd 06_Stepwise
python -m venv .venv
.venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Launch application
python -m stepwise
```
*(Alternatively, double-click [run_app.bat](run_app.bat) to launch the app automatically).*

---

## 🧪 Quality Gates & Verification (v0.5.2)

Stepwise is verified against automated test, lint, and packaging contracts:

| Inspection Area | Tooling | Result | Details |
| :--- | :--- | :---: | :--- |
| **Unit & Integration Tests** | `pytest` | **399 / 399 PASSED** | Core models/schema/packages, Win32 input/window/locks, OpenCV matcher, runner, resume safety, multi-monitor & PySide6 UI |
| **Code Style & Linting** | `ruff` | **0 Warnings, 0 Errors** | Strict PEP 8, modern Python 3.12+ idioms, and import/bugbear rules |
| **Windows OS Spikes** | Win32 API | **9 / 9 PASSED** | Per-Monitor DPI scaling, virtual screen capture, session lock detection, F12 global hotkey |
| **Packaging & Installer** | PyInstaller + Inno Setup | **3-Asset Signed Contract** | Per-user installer `App06_Stepwise_Setup_v<version>.exe` + `build-manifest.v<version>.json` + `SHA256SUMS.v<version>.txt` |

---

## 📂 Repository Structure

```text
06_Stepwise/
├── assets/
│   ├── icons/               # Application icons (.ico / .png)
│   └── images/              # Visual diagrams & documentation banners
├── docs/
│   ├── CODE_MAP.md          # Public architecture & module contract map
│   ├── USER_DATA.md         # Backup & verified restore contract
│   ├── manual/              # User manuals (EN / KO / PL)
│   ├── it-request.md        # Corporate IT & EDR security whitelist request
│   └── m0-report.md         # Windows OS spike & technical validation report
├── installer/
│   ├── setup.iss            # Canonical non-admin Inno Setup definition
│   ├── stepwise.iss         # Compatibility include wrapper for setup.iss
│   └── stepwise.spec        # PyInstaller onedir bundle specification
├── scripts/
│   ├── build.ps1            # Isolated unsigned build & provenance generator
│   ├── sign.ps1             # Interactive smartcard signing & optional publish
│   ├── release_helpers.ps1  # Artifact verification & GitHub draft-release helpers
│   └── Manage-UserData.ps1  # UserSetting backup & verified restore tool
├── src/stepwise/
│   ├── app.py / __main__.py # Application entry point, Per-Monitor V2 DPI & Qt init
│   ├── cli.py               # Standalone headless / CLI runner (.swm/.json + .xlsx/.csv)
│   ├── core/                # Models, action registry, domain errors, schema, .swm/.json I/O, variables
│   ├── engine/              # 3-section runner, action handlers, timing, preflight, results CSV
│   ├── services/            # Win32 SendInput, window/UIA, multi-monitor capture, OpenCV matcher, locks, updater
│   └── ui/                  # PySide6 UI (MainWindow + controllers, ActionTree, PropertyBuilders, dialogs, EN/KO, themes)
├── tests/                   # pytest unit/UI suite & PowerShell release/backup tests
├── RELEASE_CHECKLIST.md     # Release verification & signing checklist
└── stepwise-dev-guide.md    # Original technical design & milestone specification
```

---

## 📦 Backup, Standardization & Release

- **Architecture & Standards**: See [Public code map](docs/CODE_MAP.md) and [Suite standardization](docs/SUITE_STANDARDIZATION.md).
- **Backup & Verified Restore**: [Backup and verified restore](docs/USER_DATA.md) covers the complete `UserSetting` folder including default results (`-SettingsOnly` excludes default results; custom folders and source Excel/CSV require separate backups). Use the Windows PowerShell [backup tool](scripts/Manage-UserData.ps1). Settings save failures stay visible and keep the dialog open (see [settings, layout and UI verification](docs/STANDARDIZATION_PHASE3_5_REVIEW.md)).
- **Signed Release Pipeline**: Run `scripts/build.ps1` to create a unique `build/unsigned` bundle from a clean commit, then run `scripts/sign.ps1 -BuildRoot <printed-directory> -CertificateThumbprint <your-certificate-thumbprint>` in your interactive signing session. It signs the application before packaging and verifies three versioned assets (`App06_Stepwise_Setup_v<version>.exe`, `build-manifest.v<version>.json`, `SHA256SUMS.v<version>.txt`) without generating installer aliases or portable ZIPs. GitHub publication requires the separate `-Publish` switch and an existing remote tag at the same commit. See the current [release checklist](RELEASE_CHECKLIST.md).

---

## 👨‍💼 Project Background

This project was conceived and built not in a software vacuum, but from real-world **Finance and Business Operations experience**.

Having experienced firsthand the exhaustion and risks of manual data entry in legacy corporate environments, Stepwise was crafted to eliminate the tedious pain points of enterprise tasks with an unwavering emphasis on **simplicity, precision, and safety-first execution**.

---

## 📄 License

This project is licensed under the [MIT License](LICENSE).
