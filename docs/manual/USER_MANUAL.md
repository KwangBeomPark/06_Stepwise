# 📘 Stepwise User Manual

*Read in other languages: [English](USER_MANUAL.md) | [Polski (Polska)](USER_MANUAL.pl.md) | [한국어](USER_MANUAL.ko.md)*

---

## 💡 1. What is Stepwise? (30-Second Summary)

**Stepwise** is a reliable desktop automation assistant designed for enterprise offices and factories. It eliminates tedious, repetitive data entry by reading rows from an Excel or CSV spreadsheet and automatically typing them into enterprise software (such as SAP GUI, ERP, legacy desktop software, or internal web portals) using mouse and keyboard controls.

### ❓ How is Stepwise different from generic macros or heavy RPA?

| Feature | Generic Keyboard/Mouse Macro | Stepwise Automation |
| :--- | :--- | :--- |
| **System or Network Lag** | Blindly clicks without checking, causing **misclicks, wrong fields, or crashes** | Uses visual computer vision (`Guard`) to verify the screen state before clicking |
| **On Unexpected Error** | Continues blindly, causing **data loss, missing records, or duplicates** | Stops immediately (`Fail-Fast`) and pinpoints the exact failure reason |
| **Excel Source File** | May overwrite or corrupt the original spreadsheet | **Never modifies your original data file**; writes execution logs to a separate CSV |
| **Emergency Stop** | Difficult to interrupt; users often resort to power buttons | Immediate emergency stop via **F12** (both GUI and CLI refuse to run if F12 cannot be registered) |
| **Admin Permissions** | Requires IT administrative privileges to install | Runs out-of-the-box with **standard user permissions (No Admin required)** |

---

## 🚀 2. 5-Minute Quick Start Guide (Your First Automation)

New to Stepwise? Follow this simple tutorial to connect an Excel spreadsheet and build your first automated workflow in 5 minutes!

```
[ Quick Workflow ]
1. Open Excel Data  ➡️  2. Understand 3 Sections  ➡️  3. Add Click & Type  ➡️  4. Run & Verify
```

### Step 1: Open Your Excel or CSV Data File
1. In the **[Data Preview]** panel, click **[Choose Data File...]** or drag and drop an `.xlsx` / `.csv` file directly onto the panel.
   - Example columns: `VendorCode`, `ItemNumber`, `Quantity`, `UnitPrice`.
2. Use the contextual options bar to adjust Excel **Sheet / Header Row** or CSV **Encoding / Delimiter**, then click **[Apply]** to reload. *(If saved options do not match a new file, Stepwise prompts to retry with defaults: Header row 1 · Auto.)*
3. Your data displays in the preview table below, with horizontally scrollable clickable tags (`[+ {VendorCode}]`, `[+ {Quantity}]`), a live **status summary**, and a **status filter** (`All / Failed / Incomplete / Done / Skipped`).

---

### Step 2: Understand the 3-Section Pipeline
In the center Action Tree, you will notice three main sections:

1. **📁 SETUP (Runs once at the start)**:
   - Actions to prepare the environment (e.g., bring the ERP window to the front, enter a transaction T-Code, or navigate to the search screen).
2. **📁 PER ROW (Repeats for every data row)**:
   - **The core pipeline.** Steps placed here will execute sequentially for row 1, row 2, row 3, etc. This is where your repetitive clicking, typing, and submitting take place.
3. **📁 CLEANUP (Runs once at the end)**:
   - Finalizing steps executed after all rows finish (e.g., closing the transaction screen, saving summary notes, or notifying completion).

---

### Step 3: Add Mouse Clicks and Text Input

#### ① Click into an Input Field
1. Click the **[+ Click]** button at the bottom-left of the Action Tree.
2. A new click action is created in `PER ROW`.
3. In the right **[Properties]** panel, click **[Pick (F8)]**.
4. Your mouse cursor turns into a red crosshair. **Click the target input box on your ERP screen**. The exact X and Y coordinates are filled in automatically!

#### ② Type Data from the Excel Spreadsheet
1. Click the **[+ Type]** button at the bottom-left.
2. In the right **[Properties]** panel, click into the `Text to type:` input field.
3. Click the blue `[+ {VendorCode}]` button from the variable list. `{VendorCode}` is inserted instantly.
4. *Tip*: You can mix variables with fixed text, such as `{VendorCode} - AutoOrder`.

#### ③ Press Enter or Tab
1. To move to the next field, click **[+ Key]** and select `Tab` or `Enter`.

---

### Step 4: Run and Test Emergency Stop

1. Click the green **[▶ Run]** button on the top toolbar (or press **F5**).
2. Stepwise will begin reading row 1 of your spreadsheet, clicking the screen, and typing the data automatically.
3. **🚨 Emergency Stop (F12)**:
   - If you ever need to stop the automation immediately, press **`F12`** on your keyboard.
   - Pressing `F12` during either the countdown or active execution cleanly halts the run as `Interrupted`. If another application holds `F12`, both GUI and CLI abort launch for safety.

---

## 🛡️ 3. Built-in Safety Features (Guard & Verify)

Enterprise systems frequently encounter slow network responses, loading spinners, or error dialogs. Stepwise protects your data integrity with visual checks and stops safely whenever an expected screen state is missing:

### 1) Guard (Pre-Check): "Verify the window is open before clicking!"
- Expand **`▸ Advanced checks`** at the bottom of the Properties panel.
- On the **Guard** row, click **[📷 Capture]** to freeze your screen. *(The `F9` shortcut is dedicated to capturing the main template image of image actions.)*
- **Drag a rectangle over a unique icon or window title** that confirms the screen is ready. A **clickable thumbnail preview** appears right inside the panel (click to zoom in).
- **Result**: Stepwise checks the screen for this image before attempting the action. If the system is still loading, it waits; if it times out, it halts safely.

### 2) Verify (Post-Check): "Confirm data was saved before moving to the next row!"
- On your "Save" or "Submit" click action, use **[📷 Capture]** on the **Verify** row to capture the confirmation message or banner (e.g., *"Document saved successfully"*).
- **Result**: Stepwise confirms the transaction succeeded on screen before proceeding to the next spreadsheet row.

### 3) Search Regions & Multi-Monitor Behavior
- Capturing with `F9` stores the exact region on the chosen monitor (press `Tab` inside capture mode to switch monitors).
- When a search region is cleared (unset), **image clicks, waits, Guard, and Verify** search the **primary monitor** to avoid accidental clicks on another screen, while **Wait Until Image Disappears (`wait_image_gone`)** scans **all monitors** so overlays on secondary displays never cause false "gone" passes.
- Newly `F9`-captured `wait_image_gone` steps automatically add a **40px margin** (clamped to monitor bounds) around the captured template to tolerate minor window shifts.

---

## 📊 4. Batch Execution, Results Preservation & Duplicate Prevention

Running hundreds of records is transparent and protected against accidental re-entry:

1. **Original File Protection**:
   - Stepwise treats your original Excel/CSV file as strictly read-only. It never modifies your source data.
2. **Real-Time Result CSV & All-Monitor Failure Screenshots**:
   - As each row processes, `<MacroName>__<DataName>__results.csv` is flushed to disk after every row.
   - Each record tracks `Done`, `Failed`, or `Interrupted`, row hash, elapsed duration, and failure details. *(Rows marked `Skipped` are excluded before execution so they are not written to the CSV, but they are included when exporting results to Excel.)*
   - On failure, Stepwise captures a diagnostic screenshot across **all monitors** and displays an **inline clickable thumbnail** directly in the Run Summary dialog.
3. **Completed-Row Protection & Resume**:
   - When you restart Stepwise or reload a data file and click **[▶ Run]** or **[⏰ Schedule]**, Stepwise checks `<MacroName>__<DataName>__results.csv` for previously **`Done`** rows whose row number and data hash still match, and prompts you to **[Exclude Completed & Continue]**, **[Run From Scratch]**, or **[Cancel]**.
   - If previously completed rows changed values or the history CSV cannot be read, Stepwise warns before proceeding.
   - Right-click any row in Data Preview for **[Retry this row]** (resets status to `Pending`), **[Run only this row]** (asks confirmation if already `Done`), **[Skip this row]**, or **[Mark as Done]**.

---

## ⚡ 5. Speed Tuning & Best Practices

### 1) Dealing with Network Lag
- Choose your execution speed inside the **Preflight Check dialog** (after clicking **[▶ Run]**) or the **Night-Shift Scheduler dialog**:
  - **Normal**: Standard optimized execution speed (Recommended).
  - **Slow (+0.5s)**: Adds 0.5s safety delay between steps.
  - **Very slow (+1.0s)**: Adds 1.0s delay for severe network or server delays.

### 2) Screen Resolution & Window Placement
- Keep the target application window in a consistent position (e.g., maximized or snapped to a specific monitor).
- The bottom status bar compares your current screen resolution and DPI against the macro's reference screen profile (default `1920x1080 @100%`).

---

## ✨ 6. Key Productivity & Safety Features (v0.5.2)

- **Workflow Editing**: Undo/Redo (`Ctrl+Z` / `Ctrl+Y`), multi-select **Drag-and-Drop reordering**, right-click **Group / Ungroup**, action search, **tree filters** (`All / Guard·Verify / Disabled / Uses variables`), **Expand / Collapse All**, **`Space` to toggle enabled/disabled**, and instant single-step testing.
- **Image Previews, Menus & Shortcuts**:
  - Click any image thumbnail in Properties or Run Summary to open a full-size preview dialog.
  - Use the **Macro** menu (`Save`, `Save As Ctrl+Shift+S`, `Import .swm/.json`, `Export .swm`) and **Help** menu (`Open User Manual`, `Keyboard Shortcuts F1`, `About`, `Check for Updates`). New saves, Save As, and Export use self-contained `.swm` packages to prevent shared-image overwrites.
- **Multi-Monitor & Window Alignment**:
  - While capturing with `F8` (Pick Coordinates), `Ctrl+F8` (Pick UI Element), or `F9` (Capture Image on image actions), press **`Tab`** to switch between monitors on multi-monitor / mixed-DPI setups.
  - Add a **Window Bounds (`window_set_bounds`)** step in `SETUP` to snap the target application to a consistent position and size before running.
- **Execution Control & Overnight Scheduling**:
  - Press **`F11`** to pause/resume during a run, or **`F12`** for an immediate emergency stop.
  - Use **[⏰ Schedule]** (Armed Mode) with **Anti-Lock Jiggler** for unattended Cloud PC batches. **Reset completed rows before execution is OFF by default** and shows a warning when enabled over completed rows. Configure **Webhook Notifications** under **`Settings` → `Notifications`** tab.
- **Shared-Folder Safety & Excel Export**:
  - Opening a macro on a shared drive creates a `.lock` file to prevent concurrent overwrites; on read-only folders, Stepwise opens in **`[Read-Only]`** mode and prompts Save As.
  - Export execution results (including per-row timestamps and error reasons) cleanly into a new Excel (`.xlsx`) workbook without touching the original file.
- **Language, Themes & Verified Updates**:
  - Toggle Korean/English and Dark/Light themes live from the toolbar, and check for Authenticode-verified updates from the Help menu.

---

## ❓ Frequently Asked Questions (FAQ)

**Q1. Should I store passwords in macro steps?**  
> ⚠️ **Never.** For corporate compliance and security, do not store plain-text passwords in macro files. Please log in to your ERP or system manually before starting Stepwise.

**Q2. Foreign characters or special symbols are not typing correctly.**  
> In the `+ Type` properties panel, change the **Typing mode** to **`Paste (Clipboard)`**. Stepwise uses the Windows Clipboard to reliably enter Unicode text across all languages (Polish, Korean, German, Chinese, etc.).

**Q3. Can I use my computer for other work while Stepwise is running?**  
> Because Stepwise drives the physical keyboard and mouse, moving your mouse during execution may disrupt coordinate clicks. We recommend letting Stepwise run while you enjoy a short break or work on a secondary laptop!
