# Changelog

All notable changes to this public demo are listed here. Demo data uses fictional residents only.

## v1.0.1 — 2026-12-29

This release fixes two problems that could hide or erase medication sign-offs when the eMAR was used on more than one device, or while the hourly PointClickCare backup sync was running.

### What was broken in v1.0.0

- An open Med Pass page loaded the chart only when it first started. Every later auto-save posted that whole chart back to the host. If the hourly backup sync, or another device, had added residents or sign-offs in the meantime, those additions could be wiped from `emar-data.json`.
- Server mode turned on only when the page address was `localhost` or `127.0.0.1`. A Chromebook that opened the LAN address, such as `http://192.168.x.x:8765/`, saved only in that Chromebook's browser. The host computer did not receive those sign-offs.

### What works now

- Any page served over HTTP by the LAN server uses server mode. The page talks only to the same address that served it. Opening `local-emar.html` as a file still stays in the browser.
- Open pages check the host chart about every 15 seconds and merge in residents, medications, and sign-offs that arrived from the hourly sync or from another device.
- Saves from the LAN server (`/api/save`), the Windows launcher, and the hourly sync all go through one merge helper (`server-sync/emar_merge.py`) under a file lock:
  - Residents and medications are combined by id, then by PointClickCare source id, then by name and room.
  - Sign-offs are combined. Two devices signing off different residents at the same time both keep their work.
  - Each scheduled dose (resident + medication + date + time) keeps one sign-off. If a sign-off is already recorded, it wins and a second copy is not created.
  - The same sign-off can be updated when a nurse edits it and the incoming copy is newer.
  - A revision counter stops an older copy of the chart from dropping records that a newer save already stored.
- If the LAN server is unreachable, the device keeps charting in this demo's browser storage. When the server returns, those local sign-offs are merged back to `emar-data.json`. Earlier sign-offs are kept.

### Unchanged

- The core app is still 100% offline. There is no cloud service and no telemetry.
- The LAN server still binds only to private facility addresses (10.x, 172.16–31.x, 192.168.x) and loopback, and still refuses a public bind.
- Demo residents remain fictional. The MIT license and the not-affiliated-with-PointClickCare disclaimer are unchanged.

### Tests

```bash
python3 tests/test_sync_and_lan.py
```

Browser checks need Google Chrome and Playwright.

## v1.0.0

First public demo release: single-file offline eMAR, fictional demo residents, PDF OCR helpers, hourly backup sync, and LAN-only hosting.
