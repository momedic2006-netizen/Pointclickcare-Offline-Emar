#!/usr/bin/env python3
"""Merge local eMAR JSON documents without dropping sign-offs.

Used by the LAN server, the Windows launcher, and the hourly PCC import.
A sign-off already recorded for a scheduled slot wins over a later incoming
sign-off for that same resident / medication / date / time. Distinct PRN
doses are kept by administration id. Residents and medications are unioned
so a stale writer cannot erase records another writer added.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator


JsonDict = dict[str, Any]


def blank_state() -> JsonDict:
    return {
        "app": "local-emar",
        "version": 1,
        "settings": {"dueBeforeMinutes": 60, "lateAfterMinutes": 60, "audioEnabled": False},
        "activeNurse": {"name": "", "initials": ""},
        "residents": [],
        "administrations": [],
        "vitalsLogs": [],
        "lastBackupAt": None,
        "syncRevision": 0,
    }


def parse_state(text: str | None) -> JsonDict | None:
    if text is None:
        return None
    raw = text.strip()
    if not raw:
        return None
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("eMAR JSON must be an object")
    return normalize_state(data)


def normalize_state(data: JsonDict | None) -> JsonDict:
    base = blank_state()
    if not data:
        return base
    out = copy.deepcopy(base)
    out.update(copy.deepcopy(data))
    settings = dict(base["settings"])
    settings.update(data.get("settings") or {})
    out["settings"] = settings
    nurse = {"name": "", "initials": ""}
    nurse.update(data.get("activeNurse") or {})
    out["activeNurse"] = nurse
    out["residents"] = list(data.get("residents") or [])
    out["administrations"] = list(data.get("administrations") or [])
    out["vitalsLogs"] = list(data.get("vitalsLogs") or [])
    try:
        out["syncRevision"] = int(data.get("syncRevision") or 0)
    except (TypeError, ValueError):
        out["syncRevision"] = 0
    return out


def _stamp(record: JsonDict | None) -> str:
    if not record:
        return ""
    return str(record.get("updatedAt") or record.get("createdAt") or record.get("setAt") or "")


def _newer(incoming: JsonDict, existing: JsonDict) -> bool:
    return _stamp(incoming) > _stamp(existing)


def _slot_key(admin: JsonDict) -> tuple[str, str, str, str] | None:
    time = str(admin.get("scheduledTime") or "")
    if not time or time == "PRN":
        return None
    return (
        str(admin.get("residentId") or ""),
        str(admin.get("medId") or ""),
        str(admin.get("scheduledDate") or ""),
        time,
    )


def _resident_match(residents: list[JsonDict], incoming: JsonDict) -> JsonDict | None:
    incoming_id = incoming.get("id")
    if incoming_id:
        for resident in residents:
            if resident.get("id") == incoming_id:
                return resident
    source_id = incoming.get("sourceId")
    if source_id:
        for resident in residents:
            if resident.get("sourceId") == source_id:
                return resident
    name = incoming.get("name")
    room = incoming.get("room")
    if name:
        for resident in residents:
            if resident.get("name") == name and resident.get("room") == room:
                return resident
    return None


def _med_match(meds: list[JsonDict], incoming: JsonDict) -> JsonDict | None:
    incoming_id = incoming.get("id")
    if incoming_id:
        for med in meds:
            if med.get("id") == incoming_id:
                return med
    name = incoming.get("name")
    med_type = incoming.get("type")
    times = incoming.get("times") or []
    for med in meds:
        if med.get("name") == name and med.get("type") == med_type:
            if (med.get("times") or []) == times or not times or not (med.get("times") or []):
                return med
    return None


def _copy_fields(target: JsonDict, source: JsonDict, keys: tuple[str, ...], overwrite: bool) -> None:
    for key in keys:
        value = source.get(key)
        if value in (None, "", [], {}):
            continue
        if overwrite or target.get(key) in (None, "", [], {}):
            target[key] = copy.deepcopy(value)


RESIDENT_FIELDS = (
    "sourceId", "name", "room", "unit", "dob", "allergies", "codeStatus", "notes",
    "profile", "outStatus", "outNote", "outAt", "outBy", "returnedAt",
)
MED_FIELDS = (
    "name", "dose", "route", "times", "type", "kind", "instructions", "vitalsPrompts",
    "scheduleMode", "daysOfWeek", "intervalDays", "anchorDate", "discontinuedAt",
    "holds", "active", "endedOnPrintedMar", "timeRules", "minIntervalHours",
    "manualHold", "manualHoldFrom", "manualHoldTo",
)


def merge_residents(
    current: list[JsonDict],
    incoming: list[JsonDict],
    *,
    prefer_incoming_fields: bool,
    allow_deletes: bool,
    import_mode: bool = False,
) -> tuple[list[JsonDict], dict[str, str], dict[tuple[str, str], str]]:
    """Return merged residents plus id remap tables for incoming records."""
    if allow_deletes and prefer_incoming_fields and not import_mode:
        merged = [copy.deepcopy(r) for r in incoming]
        id_map: dict[str, str] = {}
        med_map: dict[tuple[str, str], str] = {}
        current_by_id = {r.get("id"): r for r in current if r.get("id")}
        for resident in merged:
            resident.setdefault("meds", [])
            src_id = resident.get("id")
            if src_id:
                id_map[str(src_id)] = str(src_id)
            existing = current_by_id.get(src_id) or _resident_match(current, resident)
            if not existing:
                continue
            # Keep medications the current file has if the incoming writer omitted them
            # only when this save is not a deliberate same-revision replace. Same-revision
            # saves are allowed to delete, so do not resurrect omitted meds here.
            for med in resident.get("meds") or []:
                if med.get("id") and existing.get("id") and resident.get("id"):
                    med_map[(str(resident.get("id")), str(med.get("id")))] = str(med.get("id"))
        # Same-revision replace still unions administrations later; residents follow incoming.
        return merged, id_map, med_map

    merged = [copy.deepcopy(r) for r in current]
    for resident in merged:
        resident.setdefault("meds", [])
    id_map = {}
    med_map = {}

    for incoming_res in incoming:
        incoming_res = copy.deepcopy(incoming_res)
        incoming_res.setdefault("meds", [])
        match = _resident_match(merged, incoming_res)
        incoming_id = str(incoming_res.get("id") or "")
        if not match:
            if allow_deletes and prefer_incoming_fields:
                continue
            merged.append(incoming_res)
            if incoming_id:
                id_map[incoming_id] = str(incoming_res.get("id") or incoming_id)
            for med in incoming_res.get("meds") or []:
                if incoming_id and med.get("id"):
                    med_map[(incoming_id, str(med.get("id")))] = str(med.get("id"))
            continue
        kept_id = str(match.get("id") or incoming_id)
        if incoming_id:
            id_map[incoming_id] = kept_id
        overwrite = prefer_incoming_fields and not import_mode
        if import_mode:
            _copy_fields(match, incoming_res, ("allergies", "dob", "codeStatus", "unit", "profile"), True)
            _copy_fields(match, incoming_res, RESIDENT_FIELDS, False)
        else:
            _copy_fields(match, incoming_res, RESIDENT_FIELDS, overwrite)
        match.setdefault("meds", [])
        incoming_med_ids = set()
        for incoming_med in incoming_res.get("meds") or []:
            incoming_med = copy.deepcopy(incoming_med)
            incoming_med_id = str(incoming_med.get("id") or "")
            if incoming_med_id:
                incoming_med_ids.add(incoming_med_id)
            med_match = _med_match(match["meds"], incoming_med)
            if not med_match:
                match["meds"].append(incoming_med)
                if incoming_id and incoming_med_id:
                    med_map[(incoming_id, incoming_med_id)] = incoming_med_id
                continue
            kept_med_id = str(med_match.get("id") or incoming_med_id)
            if incoming_id and incoming_med_id:
                med_map[(incoming_id, incoming_med_id)] = kept_med_id
            if import_mode:
                _copy_fields(med_match, incoming_med, MED_FIELDS, False)
            else:
                _copy_fields(med_match, incoming_med, MED_FIELDS, overwrite)
        if allow_deletes and prefer_incoming_fields and not import_mode:
            match["meds"] = [
                med for med in match["meds"]
                if not med.get("id") or str(med.get("id")) in incoming_med_ids or _med_match(incoming_res.get("meds") or [], med)
            ]
    if allow_deletes and prefer_incoming_fields and not import_mode:
        incoming_ids = {str(r.get("id")) for r in incoming if r.get("id")}
        incoming_keys = {(r.get("name"), r.get("room"), r.get("sourceId")) for r in incoming}
        merged = [
            r for r in merged
            if str(r.get("id") or "") in incoming_ids
            or (r.get("name"), r.get("room"), r.get("sourceId")) in incoming_keys
            or _resident_match(incoming, r)
        ]
    return merged, id_map, med_map


def _remap_admin(admin: JsonDict, id_map: dict[str, str], med_map: dict[tuple[str, str], str]) -> JsonDict:
    out = copy.deepcopy(admin)
    rid = str(out.get("residentId") or "")
    mid = str(out.get("medId") or "")
    if rid and rid in id_map:
        out["residentId"] = id_map[rid]
    if rid and mid and (rid, mid) in med_map:
        out["medId"] = med_map[(rid, mid)]
    return out


def merge_administrations(
    current: list[JsonDict],
    incoming: list[JsonDict],
    *,
    prefer_incoming_edits: bool,
    allow_deletes: bool,
) -> list[JsonDict]:
    merged = [copy.deepcopy(a) for a in current]
    by_id = {str(a.get("id")): idx for idx, a in enumerate(merged) if a.get("id")}
    by_slot: dict[tuple[str, str, str, str], int] = {}
    for idx, admin in enumerate(merged):
        slot = _slot_key(admin)
        if slot and slot not in by_slot and not admin.get("voided"):
            by_slot[slot] = idx

    incoming_ids = set()
    for admin in incoming:
        admin = copy.deepcopy(admin)
        admin_id = str(admin.get("id") or "")
        if admin_id:
            incoming_ids.add(admin_id)
        if admin_id and admin_id in by_id:
            idx = by_id[admin_id]
            existing = merged[idx]
            if _newer(admin, existing) or (prefer_incoming_edits and allow_deletes and admin != existing and _stamp(admin) >= _stamp(existing)):
                merged[idx] = admin
            continue
        slot = _slot_key(admin)
        if slot and slot in by_slot:
            # A sign-off already recorded for this slot wins. Do not duplicate.
            continue
        merged.append(admin)
        new_idx = len(merged) - 1
        if admin_id:
            by_id[admin_id] = new_idx
        if slot and not admin.get("voided"):
            by_slot[slot] = new_idx

    if allow_deletes and prefer_incoming_edits:
        # Same-revision writer may void or edit, but must not drop a sign-off
        # that is absent only because this payload is incomplete. Deletion of
        # administrations is not a normal UI action; keep union semantics.
        pass
    return merged


def merge_vitals(current: list[JsonDict], incoming: list[JsonDict]) -> list[JsonDict]:
    merged = [copy.deepcopy(v) for v in current]
    by_id = {str(v.get("id")): idx for idx, v in enumerate(merged) if v.get("id")}
    seen = {
        (v.get("residentId"), v.get("date"), v.get("time"), v.get("nurseInitials"), json.dumps(v.get("vitals") or {}, sort_keys=True))
        for v in merged
    }
    for vital in incoming:
        vital = copy.deepcopy(vital)
        vid = str(vital.get("id") or "")
        if vid and vid in by_id:
            idx = by_id[vid]
            if _newer(vital, merged[idx]):
                merged[idx] = vital
            continue
        key = (
            vital.get("residentId"), vital.get("date"), vital.get("time"),
            vital.get("nurseInitials"), json.dumps(vital.get("vitals") or {}, sort_keys=True),
        )
        if key in seen:
            continue
        merged.append(vital)
        seen.add(key)
        if vid:
            by_id[vid] = len(merged) - 1
    return merged


def merge_log(current: list[Any], incoming: list[Any]) -> list[Any]:
    merged = copy.deepcopy(current or [])
    seen = {json.dumps(item, sort_keys=True, default=str) for item in merged}
    for item in incoming or []:
        key = json.dumps(item, sort_keys=True, default=str)
        if key in seen:
            continue
        merged.append(copy.deepcopy(item))
        seen.add(key)
    return merged


def merge_states(
    current: JsonDict | None,
    incoming: JsonDict | None,
    *,
    import_mode: bool = False,
) -> JsonDict:
    """Merge incoming into current.

    Client saves: if the writer loaded the current revision, its field edits
    and resident deletes are kept, while administrations are still unioned so
    a concurrent sign-off cannot disappear. If the writer is stale, current
    records win field conflicts and incoming additions are unioned.

    Import mode follows the hourly sync rule: add new residents/meds/admins,
    refresh selected profile fields, and keep an existing slot sign-off.
    """
    if not current and not incoming:
        return blank_state()
    if not current:
        out = normalize_state(incoming)
        out["syncRevision"] = int(out.get("syncRevision") or 0)
        return out
    if not incoming:
        return normalize_state(current)

    current_n = normalize_state(current)
    incoming_n = normalize_state(incoming)
    current_rev = int(current_n.get("syncRevision") or 0)
    incoming_rev = int(incoming_n.get("syncRevision") or 0)
    same_revision = (not import_mode) and incoming_rev == current_rev
    prefer_incoming_fields = same_revision
    allow_deletes = same_revision

    merged = copy.deepcopy(current_n)
    if prefer_incoming_fields:
        for key, value in incoming_n.items():
            if key in ("residents", "administrations", "vitalsLogs", "goLiveLog", "syncRevision"):
                continue
            merged[key] = copy.deepcopy(value)
    else:
        if incoming_n.get("lastBackupAt") and str(incoming_n.get("lastBackupAt")) > str(merged.get("lastBackupAt") or ""):
            merged["lastBackupAt"] = incoming_n.get("lastBackupAt")
        if not merged.get("activeNurse", {}).get("initials") and incoming_n.get("activeNurse"):
            merged["activeNurse"] = copy.deepcopy(incoming_n["activeNurse"])
        if import_mode:
            pass
        elif incoming_n.get("goLive") and not merged.get("goLive"):
            merged["goLive"] = copy.deepcopy(incoming_n["goLive"])

    residents, id_map, med_map = merge_residents(
        current_n.get("residents") or [],
        incoming_n.get("residents") or [],
        prefer_incoming_fields=prefer_incoming_fields,
        allow_deletes=allow_deletes,
        import_mode=import_mode,
    )
    remapped_admins = [
        _remap_admin(admin, id_map, med_map) for admin in (incoming_n.get("administrations") or [])
    ]
    remapped_vitals = []
    for vital in incoming_n.get("vitalsLogs") or []:
        item = copy.deepcopy(vital)
        rid = str(item.get("residentId") or "")
        if rid in id_map:
            item["residentId"] = id_map[rid]
        remapped_vitals.append(item)

    merged["residents"] = residents
    merged["administrations"] = merge_administrations(
        current_n.get("administrations") or [],
        remapped_admins,
        prefer_incoming_edits=prefer_incoming_fields or import_mode,
        allow_deletes=allow_deletes,
    )
    # Import must never replace an existing slot sign-off, even if ids match poorly.
    if import_mode:
        merged["administrations"] = merge_administrations(
            current_n.get("administrations") or [],
            remapped_admins,
            prefer_incoming_edits=False,
            allow_deletes=False,
        )
    merged["vitalsLogs"] = merge_vitals(current_n.get("vitalsLogs") or [], remapped_vitals)
    merged["goLiveLog"] = merge_log(current_n.get("goLiveLog") or [], incoming_n.get("goLiveLog") or [])
    if prefer_incoming_fields and "goLive" in incoming_n:
        merged["goLive"] = copy.deepcopy(incoming_n.get("goLive"))
    merged["app"] = incoming_n.get("app") or current_n.get("app") or "local-emar"
    merged["version"] = incoming_n.get("version") or current_n.get("version") or 1
    return merged


def dumps_state(state: JsonDict) -> str:
    return json.dumps(state, indent=2, ensure_ascii=False) + "\n"


@contextmanager
def exclusive_lock(lock_path: Path) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            if handle.read(1) == b"":
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        handle.close()


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def read_json_file(path: Path) -> JsonDict | None:
    if not path.exists():
        return None
    try:
        return parse_state(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def prune_backups(snap_dir: Path, days: int = 7) -> None:
    if not snap_dir.exists():
        return
    cutoff = datetime.now() - timedelta(days=days)
    for item in snap_dir.glob("emar-backup-*.json"):
        if datetime.fromtimestamp(item.stat().st_mtime) < cutoff:
            item.unlink()


def write_redundant(data_path: Path, backup_path: Path, snap_dir: Path, state: JsonDict, retention_days: int = 7) -> None:
    text = dumps_state(state)
    json.loads(text)
    atomic_write(data_path, text)
    atomic_write(backup_path, text)
    snap_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d-%H-%M-%S")
    snap = snap_dir / f"emar-backup-{stamp}.json"
    n = 0
    while snap.exists():
        n += 1
        snap = snap_dir / f"emar-backup-{stamp}-{n}.json"
    atomic_write(snap, text)
    prune_backups(snap_dir, retention_days)


def load_current(data_path: Path, backup_path: Path) -> JsonDict | None:
    return read_json_file(data_path) or read_json_file(backup_path)


def apply_save(
    data_path: Path,
    incoming: JsonDict,
    *,
    backup_path: Path | None = None,
    snap_dir: Path | None = None,
    import_mode: bool = False,
) -> JsonDict:
    backup_path = backup_path or data_path.with_name("emar-data-backup.json")
    snap_dir = snap_dir or data_path.with_name("backups")
    lock_path = data_path.with_suffix(data_path.suffix + ".lock")
    with exclusive_lock(lock_path):
        current = load_current(data_path, backup_path)
        merged = merge_states(current, incoming, import_mode=import_mode)
        current_rev = int((current or {}).get("syncRevision") or 0)
        merged["syncRevision"] = current_rev + 1
        write_redundant(data_path, backup_path, snap_dir, merged)
        return merged


def apply_import_files(data_path: Path, incoming_paths: list[Path], backup_dir: Path | None = None) -> JsonDict:
    backup_path = data_path.with_name("emar-data-backup.json")
    snap_dir = backup_dir or data_path.with_name("backups")
    lock_path = data_path.with_suffix(data_path.suffix + ".lock")
    with exclusive_lock(lock_path):
        current = load_current(data_path, backup_path) or blank_state()
        merged = current
        for path in incoming_paths:
            incoming = read_json_file(path)
            if not incoming:
                continue
            merged = merge_states(merged, incoming, import_mode=True)
        current_rev = int((current or {}).get("syncRevision") or 0)
        merged["syncRevision"] = current_rev + 1
        write_redundant(data_path, backup_path, snap_dir, merged)
        return merged


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Merge local eMAR JSON safely")
    sub = parser.add_subparsers(dest="cmd", required=True)

    save_p = sub.add_parser("save", help="Merge a client save into emar-data.json")
    save_p.add_argument("--data", required=True)
    save_p.add_argument("--incoming", required=True, help="Path to incoming JSON, or - for stdin")

    import_p = sub.add_parser("import", help="Merge PCC/OCR JSON exports into emar-data.json")
    import_p.add_argument("--data", required=True)
    import_p.add_argument("--backup-dir", default="")
    import_p.add_argument("incoming", nargs="+")

    args = parser.parse_args(argv)
    data_path = Path(args.data)
    if args.cmd == "save":
        if args.incoming == "-":
            text = sys.stdin.read()
        else:
            text = Path(args.incoming).read_text(encoding="utf-8")
        incoming = parse_state(text)
        if incoming is None:
            print("Incoming JSON was empty.", file=sys.stderr)
            return 1
        merged = apply_save(data_path, incoming)
        sys.stdout.write(dumps_state(merged))
        return 0
    merged = apply_import_files(
        data_path,
        [Path(p) for p in args.incoming],
        Path(args.backup_dir) if args.backup_dir else None,
    )
    print(f"Imported into {data_path} at revision {merged.get('syncRevision')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
