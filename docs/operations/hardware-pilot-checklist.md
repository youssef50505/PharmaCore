# Hardware Pilot Checklist — Pharmacy Counter Terminal

Run this checklist on **every** new counter before the pharmacy goes live on it, and again after any hardware swap (printer, drawer, scanner, PC). It takes about 20 minutes and produces one signed sheet per terminal.

> Related: [Desktop & hardware operations guide](desktop-guide.md) · [First-run checklist](first-run-checklist.md) · [Go-live readiness](go-live-readiness.md)

---

## 0. Record the terminal

| Field | Value |
| :--- | :--- |
| Pharmacy / branch | |
| Terminal name (as it appears in Windows) | |
| Windows version | |
| PharmaCore desktop version | |
| Date and operator | |

---

## 1. Thermal receipt printer (80mm or 58mm)

| # | Check | How | Pass |
| :--- | :--- | :--- | :--- |
| 1.1 | Driver installed and printer visible | Windows Settings → Bluetooth & devices → Printers & scanners | ☐ |
| 1.2 | Windows test page prints | Printer properties → Print Test Page | ☐ |
| 1.3 | Printer selected in Desktop Settings | Settings → Desktop → **Thermal Receipt Printer** | ☐ |
| 1.4 | Paper width matches the roll physically loaded | 80mm roll → `80mm`; 58mm roll → `58mm` | ☐ |
| 1.5 | Test receipt prints with no Windows dialog | Settings → Desktop → **Print Test Receipt** | ☐ |
| 1.6 | Arabic renders right-to-left, letters joined, no boxes | Inspect the test receipt | ☐ |
| 1.7 | Latin text, digits and `EGP` amounts align in their columns | Inspect the test receipt | ☐ |
| 1.8 | **Calibration slip** prints | Settings → Desktop → **Print calibration slip** | ☐ |
| 1.9 | Measure the left and right blank bands with a ruler, enter them as margins, print again | Calibration panel → gutters → **Save Desktop Settings** | ☐ |
| 1.10 | Printed width now matches the roll: no clipped right column, no wasted 10mm band | Compare slip 1 and slip 2 | ☐ |
| 1.11 | The 20mm reference square on the slip measures 20mm | Ruler on the printed square | ☐ |
| 1.12 | Auto-cutter cuts cleanly between receipts (not mid-line) | Print two receipts back to back | ☐ |
| 1.13 | Receipt survives 24h of counter use without fading to unreadable | Keep the day-1 slip, compare next morning | ☐ |

**Record on the sheet:** measured left margin ____ mm, right margin ____ mm, horizontal offset ____ dots, code page ____.

**Known failure signatures**

| Symptom | Cause | Fix |
| :--- | :--- | :--- |
| Arabic prints as `??????` or boxes | Printer firmware lacks an Arabic code page, or the wrong code page number | Try code page `20` (most Xprinter/Rongta/Goojprt clones) or `31` (Epson TM); if neither renders, keep the HTML print path and do not switch on raw mode |
| Right-hand price column is cut off | Paper width set wider than the roll, or margins too small | Set the correct paper width, then raise the right margin |
| Print drifts left/right across a long receipt | Platen/paper guide misalignment | Use the horizontal offset field (dots) to compensate; if more than 30 dots is needed, reseat the roll |
| Everything prints, then a blank 15cm feeds | Driver page size mismatch | Keep `paperWidthMm` correct and disable "fit to page" in the Windows driver |

---

## 2. Cash drawer (RJ11 to printer DK port)

| # | Check | How | Pass |
| :--- | :--- | :--- | :--- |
| 2.1 | Drawer cable in the printer's **DK** port (not Ethernet) | Visual | ☐ |
| 2.2 | Drawer key switch set to **Auto / Online** | Visual | ☐ |
| 2.3 | **Test Cash Drawer** opens the drawer | Settings → Desktop → Open Cash Drawer | ☐ |
| 2.4 | A cash sale opens the drawer automatically | POS → cash sale with auto-open enabled | ☐ |
| 2.5 | Drawer does not open twice per sale | Listen during a sale; disable the driver's "kick drawer" option if it does | ☐ |
| 2.6 | Drawer closes and latches, no stuck solenoid after 10 opens | Open 10 times in a row | ☐ |

---

## 3. GS1 2D barcode scanner (USB HID keyboard wedge)

| # | Check | How | Pass |
| :--- | :--- | :--- | :--- |
| 3.1 | Scanner is a 2D area imager (reads DataMatrix), not a 1D laser | Scan a GS1 DataMatrix pack | ☐ |
| 3.2 | Interface mode is USB HID keyboard wedge | Scan into Notepad; characters appear | ☐ |
| 3.3 | Scanner ends each scan with **Enter** (or Tab, configured) | Observe the trailing newline in Notepad | ☐ |
| 3.4 | Windows keyboard layout is **US English** while scanning (or the scanner is set to Alt-Keypad mode) | Settings → Time & language → Language | ☐ |
| 3.5 | A GS1 DataMatrix scan resolves the right medicine in POS | POS → search field → scan a pack | ☐ |
| 3.6 | Batch, expiry and serial appear for the scanned pack | POS search result / pack detail | ☐ |
| 3.7 | An expired pack is blocked at the point of sale | Scan an expired pack (test pack) | ☐ |
| 3.8 | **Scanner diagnostics**: capture a scan and read the verdict | Settings → Desktop → **Start scanner capture** → scan → **Stop** | ☐ |
| 3.9 | Diagnostics reports "Scanner detected" with a machine-speed figure | Read the verdict line | ☐ |
| 3.10 | Scanning with the POS search field unfocused still captures the payload | Start capture, click elsewhere, scan | ☐ |
| 3.11 | Ten consecutive scans of the same pack do not add ten lines | Scan the same pack 10× in POS | ☐ |
| 3.12 | Wireless scanner holds a charge for a full shift | Use it for one shift | ☐ |

**Record on the sheet:** scanner brand/model ____, symbologies read (DataMatrix / EAN-13 / Code-128) ____, diagnostics verdict ____.

**Known failure signatures**

| Symptom | Cause | Fix |
| :--- | :--- | :--- |
| Arabic letters appear instead of GTIN digits | Windows Arabic keyboard layout active while the scanner sends Latin keycodes | Switch to US English layout, or program the scanner to Alt-Keypad/ASCII output. The app repairs this case automatically, but the payload should be clean at the source |
| Only the GTIN is read, batch/expiry missing | Scanner is not in GS1/FNC1 mode, so group separators are dropped | Program the scanner for GS1-128 / FNC1 output per its manual |
| Scan types into the wrong field | Search field not focused | Use main-process capture (3.8) or click the field before scanning |
| The same pack adds twice | Scanner is double-triggering, or the app received two bursts | Check the scanner's duplicate-delay setting; the app suppresses repeats within 1.5s |

---

## 4. Workstation and power

| # | Check | Pass |
| :--- | :--- | :--- |
| 4.1 | PC on a UPS, printer and drawer on the same circuit | ☐ |
| 4.2 | App starts on login and reaches the login screen within 60s | ☐ |
| 4.3 | Backups directory is on a disk with free space; USB export works | ☐ |
| 4.4 | Screen readable at counter distance (scale/dark mode set) | ☐ |
| 4.5 | Cashier can complete a cash sale, a card sale and a shift close unaided | ☐ |

---

## 5. Sign-off

| Role | Name | Signature | Date |
| :--- | :--- | :--- | :--- |
| Pharmacy owner | | | |
| Installing technician | | | |
| Cashier who tested the terminal | | | |

**Attach:** the second calibration slip (after margins were applied) and, if raw mode is enabled, the QR-bearing ESC/POS slip. Keep both with this sheet — they are the physical record of what the terminal was calibrated to.

---

## 6. Repeat triggers

Re-run sections 1–3 when: the printer, drawer, scanner or PC is replaced; the paper roll width changes; Windows is reinstalled or the keyboard layout changes; the app's printer settings are edited; or the pharmacy reports "receipts look wrong" or "scanner misses packs".
