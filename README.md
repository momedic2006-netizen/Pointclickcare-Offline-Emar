# Local eMAR Downtime

A 100% offline, single-file HTML medication administration record for assisted living and long-term care facilities during EHR downtime. It runs in Chrome, including Chromebooks, with no cloud service and no external network requests.

> **Disclaimer & Trademark Notice:** This is an independent, open-source project and is **not affiliated with, endorsed by, or sponsored by PointClickCare**. *PointClickCare* and any related product names are trademarks or registered trademarks of PointClickCare Technologies Inc. (or their respective owners). This software is provided **"as is," at your own risk**—test and verify that it works properly, including all imported orders, OCR results, and sign-offs, before relying on it during a real outage.

This repository is a public demo. It contains **fictional residents only** (John Doe, Henry Jekyll, Edward Hyde, Jane Doe, Sherlock Holmes, and Mary Shelley). Do not commit real resident PDFs, backups, or exports.

## What's new in v1.0.1

v1.0.0 could lose medication sign-offs when more than one computer, or the hourly backup import, was using the same chart. Chromebooks on the facility Wi-Fi also often saved only in that Chromebook's browser, so the host computer never saw the work.

**What was broken**

- If a Med Pass page was left open, it loaded the chart only when it first opened. Later auto-saves sent that old copy back to the host and could wipe sign-offs or residents that the hourly PointClickCare backup sync, or another device, had added in the meantime.
- Server saving turned on only when the address was `localhost` or `127.0.0.1`. A Chromebook that opened `http://192.168.x.x:8765/` stayed in browser-only mode. Sign-offs looked saved on that Chromebook, but they were not written to `emar-data.json` on the host.

**What works now**

- Any device that opens the page from the LAN server, including a Chromebook at a private address such as `http://192.168.1.20:8765/`, saves to the host chart.
- Open pages check the host chart about every 15 seconds and pick up residents, medications, and sign-offs added by the hourly sync or by another device. Staff do not need to refresh.
- Saves from the LAN server, the Windows launcher, and the hourly sync are merged together. Two Chromebooks can sign off different residents at the same time and both sign-offs stay. A later save cannot erase a resident the hourly import just added. If a dose is already signed off for the same resident, medication, date, and time, that existing sign-off is kept and is not duplicated.

**If the server goes down**

The Chromebook keeps charting in this demo's browser storage. When the LAN server is started again, those offline sign-offs are merged back onto the host chart. Earlier sign-offs stay.

Standalone use (opening `local-emar.html` as a file, with no LAN server) is unchanged and still stays in the browser unless a JSON file is linked.

The app is still 100% offline. The LAN server still listens only on private facility addresses and still refuses a public bind. There is still no cloud service and no telemetry.

### Short LAN test for facility staff

Use the fictional demo residents only.

1. On the host computer, start the LAN server: `python3 server-sync/serve-lan.py --port 8765`, or run `server-sync/serve-lan.ps1` on Windows. Write down the printed address, for example `http://192.168.1.20:8765/`.
2. On a Chromebook on the same Wi-Fi, open that address. Do not use `localhost`. Sign off a demo dose, such as a Due Now medication for John Doe.
3. On the host computer, open `emar-data.json` (or reload the same LAN page on the host) and confirm that sign-off is there.
4. Open the same LAN address on a second Chromebook. Sign off a different demo resident on each Chromebook at about the same time. Both sign-offs should remain on the host.
5. Stop the server on the host. On a Chromebook, sign off another demo dose. The page should keep working from that Chromebook. Start the server again. Within a short time the offline sign-off should appear in `emar-data.json`, and the earlier sign-offs should still be there.

A longer technical checklist is under **How LAN sync and merging work**. Change history is in [CHANGELOG.md](CHANGELOG.md).

## Screenshots

Med Pass board with the six fictional demo residents:

![Med Pass demo board](docs/med-pass-demo.png)

Resident profile and emergency contacts, opened by clicking the resident name during Med Pass:

![Resident profile demo](docs/resident-profile-demo.png)

## What is included

| Path | Purpose |
| --- | --- |
| `local-emar.html` | Standalone offline eMAR. Demo data loads on first open. |
| `sample-demo-data.json` | JSON backup of the six fictional residents. |
| `Start-Local-eMAR.bat` / `Start-Local-eMAR.ps1` | Windows loopback launcher with atomic saves and 7-day rolling snapshots. |
| `ocr/` | PDF-to-OCR converter and parser for scanned MAR or profile PDFs. |
| `server-sync/` | Hourly folder/share import, LAN-only hosting, and the shared chart-merge helper. |
| `tests/test_sync_and_lan.py` | Automated checks for LAN saving, merge, and offline catch-up. |
| `CHANGELOG.md` | What changed in each release. |
| `docs/` | Screenshots of the demo. |

## Standalone mode

1. Download or clone this repository.
2. Open `local-emar.html` in Chrome, or double-click `Start-Local-eMAR.bat` on Windows.
3. Skip or finish the Quick Tour.
4. The Med Pass board shows the six fictional residents on first open, when this demo's browser storage is empty.

Demo storage uses the prefix `local-emar-demo-v1` (`local-emar-demo-v1`, `local-emar-demo-v1-backup`, `local-emar-demo-v1-preimport`). Testing this file on a Chromebook that already has a live facility copy does not read or overwrite the live `local-emar-v1` data.

Scheduled demo times are placed relative to the clock when the demo is first created, so Due Now, Upcoming, Vitals / Weights Only, and All Done tiles are visible whenever the demo is opened. `sample-demo-data.json` is a snapshot of that demo and can be restored from **Reports & Backup**.

### Demo residents

- **Doe, John** — Room 101A, South Hall. AM/PM/HS lisinopril, metoprolol with BP/HR, and acetaminophen 500 mg every 6 hours PRN. Allergy: Penicillin. Emergency contact: Jane Doe, 555-0101. Provider: Dr. Gregory House, MD.
- **Jekyll, Henry** — Room 102B, South Hall. Scheduled medication, a weekly weight / blood glucose task (purple tile), and Experimental Herbal Tonic marked ON HOLD. Contact: Gabriel Utterson, 555-0142. Provider: Dr. Hastie Lanyon, MD.
- **Hyde, Edward** — Room 103A, South Hall. Evening medication, PRN comfort/agitation medication, and sample sign-offs and vitals in Recent Vitals & Sign-Off History. Contact: Richard Enfield, 555-0147. Provider: Dr. Henry Jekyll, MD.
- **Doe, Jane** — Room 104B, South Hall. Scheduled doses already signed off, so the tile is white / All Done. Use **Out / LOA** to try Left w/ Meds or Left w/o Meds. Contact: John Doe, 555-0102. Provider: Dr. Meredith Grey, MD.
- **Holmes, Sherlock** — Room 201A, North Hall. Scheduled medication, a vitals-required order, and a PRN. Contact: Mycroft Holmes, 555-0199. Provider: Dr. John Watson, MD.
- **Shelley, Mary** — Room 202B, North Hall. Scheduled medication plus a safety check / bathroom reminder. That reminder stays a standard Due Now tile, not purple. Contact: Percy Shelley, 555-0188. Provider: Dr. Victor Frankenstein, MD.

Phone numbers use the fictional 555-01xx range. Addresses in resident notes are fictional.

### Supervisor PIN

The default demo Supervisor / Admin PIN is **0911**. It is required to add, edit, hold, or delete a medication, and to set the emergency go-live start time. Routine sign-offs do not require the PIN.

### Loading real MAR PDFs or a JSON backup

- **Import** accepts PointClickCare MAR PDFs, CSV, or pasted text. Importing replaces or merges orders after review.
- **Import Resident Profile PDF(s)** matches profile sheets to residents already loaded and updates profile fields only.
- **Reports & Backup** can restore `sample-demo-data.json` or another JSON backup.
- **Residents → Load Demo Data** reloads the six fictional residents.
- **Clear All Data** clears this demo's local storage. The demo does not reload automatically after a clear, because the empty saved state is kept. Use Load Demo Data to bring the fictional residents back.

Click a resident name during Med Pass, or **Profile / Contacts**, to open emergency contacts, providers, allergies, code status, and diagnoses.

## PDF-to-OCR pipeline

`ocr/pdf_to_ocr.py` detects whether a PDF already has selectable text or is a scanned image. Scanned pages are converted to a searchable PDF with `ocrmypdf` when available, otherwise `pdftoppm` + `tesseract`. It then parses MAR orders, administration sign-offs (codes, initials, dates, and times), and resident profile contacts/providers into local eMAR JSON.

Windows users can drag PDFs onto `ocr/Convert-PDFs-To-OCR.bat`.

```bash
cd ocr
python3 pdf_to_ocr.py --check-deps
python3 pdf_to_ocr.py --demo-test
python3 pdf_to_ocr.py samples/sample-scanned-admin-sheet.pdf --out-dir ocr-output
```

`ocr/samples/sample-scanned-admin-sheet.pdf` is a made-up image-only MAR for fictional resident Doe, John, Room 101A. It has no embedded text layer, so it requires OCR.

Install helpers:

- `ocr/Install-Dependencies.ps1` uses winget for Python, Tesseract OCR, and Poppler, then pip for the optional packages in `ocr/requirements.txt`.
- OCR programs are not committed as binaries.

## Hourly server sync and LAN-only hosting

`server-sync/sync-emar-backup.ps1` reads `server-sync/config.json` (copy `config.example.json`), pulls `.zip` and `.pdf` exports from a local folder or network share such as `\\server\share\emarbackup`, and calls `../ocr/pdf_to_ocr.py` when OCR or parsing is needed. Writes are atomic. Timestamped backups older than 7 days are removed. Existing sign-offs for the same resident, medication, date, and time are kept, so a later import does not replace a downtime sign-off already stored in the output JSON.

1. Copy `server-sync/config.example.json` to `server-sync/config.json` and set `sourcePath`.
2. Run `server-sync/Install-Hourly-Task.ps1` to register the hourly Windows task.
3. Run `server-sync/Uninstall-Hourly-Task.ps1` to remove it.

LAN-only hosting:

```bash
python3 server-sync/serve-lan.py --port 8765
```

or `server-sync/serve-lan.ps1`.

The server binds only to private RFC1918 addresses (10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16) and loopback. It refuses a public bind address and does not bind `0.0.0.0`. It serves `local-emar.html` and the same `/api/load` and `/api/save` endpoints used by the Windows launcher, with atomic JSON saves and 7-day rolling backups.

## How LAN sync and merging work

Any device that opens the page from the LAN server, including a Chromebook at `http://192.168.x.x:8765/`, uses server mode. The page no longer requires `localhost` or `127.0.0.1`. The HTML app still makes no external network requests: it talks only to the same origin that served it.

Open pages poll `/api/load` about every 15 seconds and merge the server file into the in-memory chart. A nurse does not need to refresh to see residents, medications, or PointClickCare administrations added by the hourly import or by another device.

Every `/api/save` merges the posted chart with the current `emar-data.json` under a file lock. The hourly sync uses that same lock and merge helper (`server-sync/emar_merge.py`). A stale browser tab cannot overwrite records another writer added.

Merge rules:

- Residents and medications are unioned by id, then by PointClickCare `sourceId`, then by name and room. A stale save cannot delete a resident the hourly import just added.
- Administrations are unioned. Two Chromebooks signing off different residents at the same time both keep their sign-offs.
- A scheduled slot is resident + medication + date + time. If a sign-off is already recorded for that slot, it wins and a second copy is not created. This is the same rule the hourly sync uses for downtime sign-offs versus later PCC administrations.
- The same administration id may be updated when a nurse edits that sign-off and the incoming `updatedAt` is newer.
- PRN doses are kept by administration id, so separate PRN sign-offs are not collapsed into one slot.
- Each successful save or import increments `syncRevision`. A writer that loaded an older revision is treated as stale: existing server fields win conflicts, and the stale writer's new sign-offs are still added.

If the LAN server is unreachable, the device keeps charting in this demo's browser storage (`local-emar-demo-v1`). When the server returns, the page merges local sign-offs back to `emar-data.json` and does not drop either side.

Standalone `file://` use is unchanged and still stays in the browser unless a JSON file is linked.

### Test on a real facility LAN

1. On the host computer, run `python3 server-sync/serve-lan.py --port 8765` or `server-sync/serve-lan.ps1`.
2. Confirm the printed URLs are private addresses only, such as `http://192.168.1.20:8765/`. The process must not be reachable from the public internet, and the host firewall should allow the port only on the facility LAN.
3. On a Chromebook, open one of those LAN URLs, not `localhost`. Sign off a demo dose and confirm `emar-data.json` on the host updates.
4. Leave that page open. Run a sync or copy a newer `emar-data.json` with an extra fictional resident. Within about 15 seconds the open page should show the new resident. Sign off another dose and confirm the imported resident is still in the file.
5. Open the same LAN URL on a second Chromebook. Sign off different residents on each device at the same time. Both sign-offs should remain in `emar-data.json`.
6. Disconnect the host or stop the server, sign off a dose on the Chromebook, then start the server again. The offline sign-off should reappear in `emar-data.json` without removing earlier sign-offs.

Automated checks:

```bash
python3 tests/test_sync_and_lan.py
```

The browser cases need Google Chrome and Playwright. They open the page at a non-localhost private address, simulate an import while the page stays open, and confirm an offline sign-off syncs back.

## Key features

- Resident tiles colored Late/Overdue (red), Due Now (amber), Vitals / Weights Only (purple), Upcoming (blue), and All Done (white).
- 12-hour shift filter (Day 6a–6p, Night 6p–6a) with carryover of unsigned prior-shift passes.
- Sign-off codes: Given, Held, Refused, Left w/ Meds, Left w/o Meds.
- Vitals prompts only on orders that require them.
- ON HOLD orders cannot be signed off.
- PRN duplicate warnings use the interval written on the order, plus a 1-hour PRN follow-up.
- Resident Out / LOA with optional bulk Left w/ Meds or Left w/o Meds.
- Offline MAR PDF and ZIP export, CSV export, and JSON backup/restore.
- Nurse Quick Tour / Help.

## Privacy, HIPAA, and clinical disclaimer

- The HTML app makes no external network requests. Data stays in the browser's local storage, or in local JSON files written by the launcher or LAN server.
- The sample residents, contacts, providers, and scanned administration sheet in this repository are fictional.
- Do not upload real resident documents to a public repository.
- **Independent project / trademark notice:** This project is not affiliated with, endorsed by, or sponsored by PointClickCare. PointClickCare is a trademark of PointClickCare Technologies Inc. Use at your own risk and verify thoroughly before clinical use.
- This software is an emergency downtime aid. It does not replace the facility EHR, clinical judgment, or required documentation procedures. Verify imported orders and sign-offs before relying on them during an outage.

## License

MIT License. See [LICENSE](LICENSE).
