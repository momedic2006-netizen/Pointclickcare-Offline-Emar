#!/usr/bin/env python3
"""Reproduce and prove the LAN save / merge fixes.

Uses fictional demo residents only.
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "server-sync" / "serve-lan.py"
sys.path.insert(0, str(ROOT / "server-sync"))

from emar_merge import apply_import_files, apply_save, blank_state, merge_states  # noqa: E402


def free_port() -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def private_lan_ip() -> str | None:
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("192.168.255.255", 1))
        ip = sock.getsockname()[0]
        sock.close()
    except OSError:
        return None
    if ip.startswith("127."):
        return None
    parts = [int(p) for p in ip.split(".")]
    if parts[0] == 10:
        return ip
    if parts[0] == 192 and parts[1] == 168:
        return ip
    if parts[0] == 172 and 16 <= parts[1] <= 31:
        return ip
    return None


def http_json(url: str, payload: dict | None = None, timeout: float = 5) -> tuple[int, str]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="GET" if payload is None else "POST")
    if payload is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return res.status, res.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def wait_http(url: str, timeout: float = 8) -> None:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as res:
                if res.status == 200:
                    return
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(0.1)
    raise RuntimeError(f"server did not start: {url} ({last})")


def resident(rid: str, name: str, room: str, med_id: str, med_name: str) -> dict:
    return {
        "id": rid,
        "name": name,
        "room": room,
        "unit": "South Hall",
        "allergies": "",
        "meds": [{
            "id": med_id,
            "name": med_name,
            "dose": "1 tablet",
            "route": "PO",
            "times": ["08:00"],
            "type": "scheduled",
            "kind": "medication",
            "active": True,
            "holds": [],
        }],
    }


def admin(aid: str, rid: str, mid: str, initials: str, stamp: str) -> dict:
    return {
        "id": aid,
        "residentId": rid,
        "medId": mid,
        "scheduledDate": "2026-12-29",
        "scheduledTime": "08:00",
        "status": "Given",
        "adminDate": "2026-12-29",
        "adminTime": "08:05",
        "nurseInitials": initials,
        "nurseName": "Demo Nurse",
        "vitals": {},
        "notes": "",
        "createdAt": stamp,
        "updatedAt": stamp,
        "audit": [],
    }


def base_chart() -> dict:
    state = blank_state()
    state["residents"] = [
        resident("demo_john_doe", "Doe, John", "101A", "demo_john_lisinopril", "Lisinopril 10 mg"),
        resident("demo_jane_doe", "Doe, Jane", "104B", "demo_jane_amlodipine", "Amlodipine 5 mg"),
    ]
    state["administrations"] = []
    state["syncRevision"] = 1
    return state


class MergeUnitTests(unittest.TestCase):
    def test_existing_slot_signoff_wins_and_is_not_duplicated(self) -> None:
        current = base_chart()
        current["administrations"] = [admin("adm_local", "demo_john_doe", "demo_john_lisinopril", "AB", "2026-12-29T08:05:00")]
        incoming = base_chart()
        incoming["administrations"] = [admin("adm_pcc", "demo_john_doe", "demo_john_lisinopril", "PC", "2026-12-29T09:00:00")]
        merged = merge_states(current, incoming, import_mode=True)
        self.assertEqual(len(merged["administrations"]), 1)
        self.assertEqual(merged["administrations"][0]["id"], "adm_local")
        self.assertEqual(merged["administrations"][0]["nurseInitials"], "AB")

    def test_stale_save_keeps_imported_resident_and_new_signoff(self) -> None:
        disk = base_chart()
        imported = base_chart()
        imported["residents"].append(resident("demo_henry_jekyll", "Jekyll, Henry", "102B", "demo_jekyll_tonic", "Experimental Herbal Tonic"))
        imported["administrations"] = [admin("adm_pcc_jane", "demo_jane_doe", "demo_jane_amlodipine", "PC", "2026-12-29T07:50:00")]
        disk = merge_states(disk, imported, import_mode=True)
        disk["syncRevision"] = 4
        stale = base_chart()
        stale["syncRevision"] = 1
        stale["administrations"] = [admin("adm_john", "demo_john_doe", "demo_john_lisinopril", "JN", "2026-12-29T08:10:00")]
        merged = merge_states(disk, stale, import_mode=False)
        names = {r["name"] for r in merged["residents"]}
        ids = {a["id"] for a in merged["administrations"]}
        self.assertIn("Jekyll, Henry", names)
        self.assertIn("adm_pcc_jane", ids)
        self.assertIn("adm_john", ids)


class LanServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.port = free_port()
        self.bind = "127.0.0.1"
        self.proc = subprocess.Popen(
            [sys.executable, str(SERVER), "--bind", self.bind, "--port", str(self.port), "--data-dir", str(self.data_dir)],
            cwd=str(ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        wait_http(f"http://{self.bind}:{self.port}/api/load")

    def tearDown(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.tmp.cleanup()

    def load(self) -> dict:
        status, body = http_json(f"http://{self.bind}:{self.port}/api/load")
        self.assertEqual(status, 200)
        return json.loads(body) if body.strip() else blank_state()

    def save(self, state: dict) -> dict:
        status, body = http_json(f"http://{self.bind}:{self.port}/api/save", state)
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def test_public_bind_is_refused(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SERVER), "--bind", "8.8.8.8", "--port", str(free_port())],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=5,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("non-private", proc.stdout + proc.stderr)

    def test_stale_client_cannot_clobber_hourly_import(self) -> None:
        saved = self.save(base_chart())
        stale_client = json.loads(json.dumps(saved))
        incoming = self.data_dir / "incoming-pcc.json"
        imported = base_chart()
        imported["residents"].append(
            resident("demo_edward_hyde", "Hyde, Edward", "103A", "demo_hyde_trazodone", "Trazodone 50 mg")
        )
        imported["administrations"] = [
            admin("adm_pcc_jane", "demo_jane_doe", "demo_jane_amlodipine", "PC", "2026-12-29T07:55:00")
        ]
        incoming.write_text(json.dumps(imported), encoding="utf-8")
        apply_import_files(self.data_dir / "emar-data.json", [incoming], self.data_dir / "backups")

        stale_client["administrations"] = [
            admin("adm_john_device", "demo_john_doe", "demo_john_lisinopril", "JN", "2026-12-29T08:12:00")
        ]
        merged = self.save(stale_client)
        names = {r["name"] for r in merged["residents"]}
        ids = {a["id"] for a in merged["administrations"]}
        self.assertIn("Hyde, Edward", names)
        self.assertIn("Doe, John", names)
        self.assertIn("adm_pcc_jane", ids)
        self.assertIn("adm_john_device", ids)
        disk = self.load()
        self.assertEqual({r["name"] for r in disk["residents"]}, names)
        self.assertEqual({a["id"] for a in disk["administrations"]}, ids)

    def test_two_clients_saving_concurrently_keep_both_signoffs(self) -> None:
        saved = self.save(base_chart())
        client_a = json.loads(json.dumps(saved))
        client_b = json.loads(json.dumps(saved))
        client_a["administrations"] = [
            admin("adm_john_a", "demo_john_doe", "demo_john_lisinopril", "AA", "2026-12-29T08:01:00")
        ]
        client_b["administrations"] = [
            admin("adm_jane_b", "demo_jane_doe", "demo_jane_amlodipine", "BB", "2026-12-29T08:02:00")
        ]
        errors: list[str] = []

        def worker(payload: dict) -> None:
            try:
                self.save(payload)
            except Exception as exc:  # noqa: BLE001
                errors.append(str(exc))

        threads = [threading.Thread(target=worker, args=(client_a,)), threading.Thread(target=worker, args=(client_b,))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        disk = self.load()
        ids = {a["id"] for a in disk["administrations"]}
        self.assertEqual(ids, {"adm_john_a", "adm_jane_b"})
        slots = [(a["residentId"], a["medId"], a["scheduledDate"], a["scheduledTime"]) for a in disk["administrations"]]
        self.assertEqual(len(slots), len(set(slots)))


class BrowserLanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        try:
            from playwright.sync_api import sync_playwright  # noqa: F401
        except ImportError as exc:
            raise unittest.SkipTest(f"playwright is required for browser tests: {exc}") from exc
        chrome = "/usr/bin/google-chrome"
        if not Path(chrome).exists():
            raise unittest.SkipTest("Google Chrome is required for browser tests")
        cls.lan_ip = private_lan_ip()
        if not cls.lan_ip:
            raise unittest.SkipTest("No private LAN IPv4 address is available")

    def setUp(self) -> None:
        from playwright.sync_api import sync_playwright

        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.port = free_port()
        chart = base_chart()
        (self.data_dir / "emar-data.json").write_text(json.dumps(chart, indent=2), encoding="utf-8")
        self.proc = subprocess.Popen(
            [sys.executable, str(SERVER), "--bind", self.lan_ip, "--port", str(self.port), "--data-dir", str(self.data_dir)],
            cwd=str(ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.base = f"http://{self.lan_ip}:{self.port}"
        wait_http(self.base + "/api/load")
        self.pw = sync_playwright().start()
        self.browser = self.pw.chromium.launch(
            executable_path="/usr/bin/google-chrome",
            headless=True,
            args=["--no-sandbox"],
        )

    def tearDown(self) -> None:
        self.browser.close()
        self.pw.stop()
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.tmp.cleanup()

    def open_page(self):
        context = self.browser.new_context()
        page = context.new_page()
        page.goto(self.base + "/", wait_until="domcontentloaded")
        page.wait_for_function("() => window.__emarTest && window.__emarTest.isServerMode()")
        return context, page

    def test_non_localhost_lan_client_uses_server_mode(self) -> None:
        self.assertNotIn(self.lan_ip, ("127.0.0.1", "localhost"))
        context, page = self.open_page()
        try:
            self.assertTrue(page.evaluate("() => window.__emarTest.isServerMode()"))
            pill = page.locator("#savePill").inner_text()
            self.assertIn("emar-data.json", pill)
            page.evaluate(
                """() => {
                  const state = window.__emarTest.getState();
                  state.administrations.push({
                    id: "adm_lan_john",
                    residentId: "demo_john_doe",
                    medId: "demo_john_lisinopril",
                    scheduledDate: "2026-12-29",
                    scheduledTime: "08:00",
                    status: "Given",
                    adminDate: "2026-12-29",
                    adminTime: "08:06",
                    nurseInitials: "LN",
                    nurseName: "LAN Nurse",
                    vitals: {},
                    notes: "",
                    createdAt: "2026-12-29T08:06:00",
                    updatedAt: "2026-12-29T08:06:00",
                    audit: []
                  });
                  return window.__emarTest.save();
                }"""
            )
            page.wait_for_timeout(500)
            disk = json.loads((self.data_dir / "emar-data.json").read_text(encoding="utf-8"))
            ids = {a["id"] for a in disk["administrations"]}
            self.assertIn("adm_lan_john", ids)
        finally:
            context.close()

    def test_open_page_picks_up_import_and_save_does_not_clobber(self) -> None:
        context, page = self.open_page()
        try:
            page.wait_for_function("() => (document.getElementById('savePill') || {}).textContent.includes('Saved')")
            incoming = self.data_dir / "incoming-pcc.json"
            imported = base_chart()
            imported["residents"].append(
                resident("demo_mary_shelley", "Shelley, Mary", "202B", "demo_shelley_check", "Safety check")
            )
            incoming.write_text(json.dumps(imported), encoding="utf-8")
            apply_import_files(self.data_dir / "emar-data.json", [incoming], self.data_dir / "backups")
            self.assertFalse(
                page.evaluate("() => (window.__emarTest.getState().residents || []).some((r) => r.name === 'Shelley, Mary')")
            )
            page.wait_for_function(
                """() => {
                  const state = window.__emarTest.getState();
                  return (state.residents || []).some((r) => r.name === "Shelley, Mary");
                }""",
                timeout=25000,
            )
            page.evaluate(
                """() => {
                  const state = window.__emarTest.getState();
                  state.administrations.push({
                    id: "adm_after_import",
                    residentId: "demo_john_doe",
                    medId: "demo_john_lisinopril",
                    scheduledDate: "2026-12-29",
                    scheduledTime: "08:00",
                    status: "Given",
                    adminDate: "2026-12-29",
                    adminTime: "08:20",
                    nurseInitials: "OP",
                    vitals: {},
                    notes: "",
                    createdAt: "2026-12-29T08:20:00",
                    updatedAt: "2026-12-29T08:20:00",
                    audit: []
                  });
                  return window.__emarTest.save();
                }"""
            )
            disk = json.loads((self.data_dir / "emar-data.json").read_text(encoding="utf-8"))
            names = {r["name"] for r in disk["residents"]}
            ids = {a["id"] for a in disk["administrations"]}
            self.assertIn("Shelley, Mary", names)
            self.assertIn("adm_after_import", ids)
        finally:
            context.close()

    def test_offline_signoff_syncs_back_when_server_returns(self) -> None:
        context, page = self.open_page()
        try:
            self.proc.terminate()
            self.proc.wait(timeout=5)
            page.evaluate(
                """() => {
                  const state = window.__emarTest.getState();
                  state.administrations.push({
                    id: "adm_offline_jane",
                    residentId: "demo_jane_doe",
                    medId: "demo_jane_amlodipine",
                    scheduledDate: "2026-12-29",
                    scheduledTime: "08:00",
                    status: "Given",
                    adminDate: "2026-12-29",
                    adminTime: "08:30",
                    nurseInitials: "OF",
                    vitals: {},
                    notes: "offline",
                    createdAt: "2026-12-29T08:30:00",
                    updatedAt: "2026-12-29T08:30:00",
                    audit: []
                  });
                  localStorage.setItem("local-emar-demo-v1", JSON.stringify(state));
                  return window.__emarTest.save();
                }"""
            )
            page.wait_for_function("() => window.__emarTest.isOffline()")
            local = json.loads(page.evaluate("() => localStorage.getItem('local-emar-demo-v1')"))
            self.assertTrue(any(a["id"] == "adm_offline_jane" for a in local["administrations"]))

            self.proc = subprocess.Popen(
                [sys.executable, str(SERVER), "--bind", self.lan_ip, "--port", str(self.port), "--data-dir", str(self.data_dir)],
                cwd=str(ROOT),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            wait_http(self.base + "/api/load")
            deadline = time.time() + 20
            found = False
            while time.time() < deadline:
                disk = json.loads((self.data_dir / "emar-data.json").read_text(encoding="utf-8"))
                if any(a.get("id") == "adm_offline_jane" for a in disk.get("administrations") or []):
                    found = True
                    break
                page.evaluate("() => window.__emarTest.save()")
                time.sleep(0.5)
            self.assertTrue(found, "offline sign-off did not sync back to the server")
        finally:
            context.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
