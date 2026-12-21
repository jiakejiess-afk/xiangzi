#!/usr/bin/env python3
"""Initialize and track Amazon-DE image projects. No generation, network, or visual QA."""
import argparse
import csv
import hashlib
import io
import json
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "assets"
SLOTS = {f"{g}{i:02d}": size for g, size in (
    ("A", (1200, 1500)), ("B", (1464, 600)), ("C", (600, 450))
) for i in range(1, 8)}
METADATA = ("product-facts.json", "style-lock.json", "design-plan.csv", "review.json")

def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))

def write_json(path, data):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                    delete=False) as f:
        tmp = Path(f.name)
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)

def validate_id(slot):
    if slot not in SLOTS:
        raise ValueError(f"Unknown slot: {slot}")
    return slot

def load_review(root):
    result = read_json(root / "review.json")
    if set(result.get("slots", {})) != set(SLOTS):
        raise ValueError("Review slots do not match fixed Amazon DE 21-slot specification")
    return result

def safe_candidate(root, relative):
    path = Path(relative)
    if path.is_absolute():
        raise ValueError("Use project-relative candidate paths")
    actual = (root / path).resolve()
    if not actual.is_relative_to((root / "candidates").resolve()):
        raise ValueError("Candidate must reside under project/candidates")
    if not actual.is_file():
        raise ValueError(f"Missing candidate: {relative}")
    return actual

def inspect_bytes(blob, slot):
    try:
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError("Pillow required for image inspection; unavailable") from exc
    with Image.open(io.BytesIO(blob)) as im:
        fmt = im.format
        size = im.size
        orientation = im.getexif().get(274, 1)
        if fmt not in ("PNG", "JPEG"):
            raise ValueError(f"{slot}: PNG/JPEG required; detected {fmt}")
        if size != SLOTS[slot] or orientation != 1:
            raise ValueError(f"{slot}: expected {SLOTS[slot]} and normal orientation; got {size}, EXIF {orientation}")
        if im.mode not in ("RGB", "RGBA"):
            raise ValueError(f"{slot}: RGB/RGBA required, detected {im.mode}")
        if im.mode == "RGBA" and im.getchannel("A").getextrema() != (255,255):
            raise ValueError(f"{slot}: image must have an opaque final background")
    with Image.open(io.BytesIO(blob)) as im:
        im.load()
    return {"sha256": hashlib.sha256(blob).hexdigest(), "format": fmt, "width": size[0], "height": size[1]}

def initialize(root):
    if root.exists() and any(root.iterdir()):
        raise ValueError("Project directory not empty; use status to resume")
    root.mkdir(parents=True, exist_ok=True)
    for name in METADATA[:3]:
        shutil.copyfile(ASSETS / name, root / name)
    for name in ("prompts", "candidates", "originals"):
        (root / name).mkdir()
    write_json(root / "review.json", {"schema": 1, "slots": {s: {"history": [], "current": None} for s in SLOTS}})
    print(f"Initialized {len(SLOTS)} slots in {root}")

def record(root, slot, path, note):
    if not note.strip():
        raise ValueError("Actual visual QA note required")
    review = load_review(root)
    actual = safe_candidate(root, path)
    info = inspect_bytes(actual.read_bytes(), slot)
    entry = review["slots"][slot]
    if entry["current"]:
        entry["history"].append(entry["current"])
    entry["current"] = {**info, "file": str(actual.relative_to(root)), "version": len(entry["history"])+1,
                        "qa_note": note, "approval": None}
    write_json(root / "review.json", review)
    print(f"{slot}: recorded v{entry['current']['version']}; user approval required")

def check_current(root, slot, cur):
    if not cur:
        raise ValueError(f"{slot}: missing candidate")
    path = safe_candidate(root, cur["file"])
    blob = path.read_bytes()
    info = inspect_bytes(blob, slot)
    if any(info[k] != cur.get(k) for k in info):
        raise ValueError(f"{slot}: candidate changed; re-record and obtain approval")
    return blob, info

def approve(root, slot, evidence):
    if not evidence.strip():
        raise ValueError("Explicit user approval evidence required")
    review = load_review(root)
    cur = review["slots"][slot]["current"]
    _, info = check_current(root, slot, cur)
    cur["approval"] = {"evidence": evidence, "sha256": info["sha256"], "version": cur["version"]}
    write_json(root / "review.json", review)
    print(f"{slot}: approved v{cur['version']}")

def approved(cur, info):
    a = cur.get("approval") or {}
    return bool(a.get("evidence") and a.get("sha256") == info["sha256"] and a.get("version") == cur["version"] and cur.get("qa_note"))

def status(root):
    review = load_review(root)
    for slot, entry in review["slots"].items():
        cur = entry["current"]
        if not cur:
            print(slot, "pending")
            continue
        try:
            _, info = check_current(root, slot, cur)
            print(slot, "approved" if approved(cur, info) else "awaiting-user-review", f"v{cur['version']}")
        except (OSError, ValueError, RuntimeError) as e:
            print(slot, "invalid", str(e))

def validate_design(root):
    with (root / "design-plan.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    if len(rows) != len(SLOTS) or {r["id"] for r in rows} != set(SLOTS):
        raise ValueError("Design plan must contain each of the 21 slots exactly once")
    for row in rows:
        slot = row["id"]
        if (int(row["width"]), int(row["height"])) != SLOTS[slot]:
            raise ValueError(f"{slot}: incorrect design plan size")
        # A01 deliberately no copy. Some other modules may intentionally contain no copy.
        for key in ("selling_point", "layout", "photo_refs", "fact_evidence", "method"):
            if not row.get(key, "").strip():
                raise ValueError(f"{slot}: fill design-plan field {key}")
        if slot == "A01" and (row.get("headline_de") or row.get("short_copy_de")):
            raise ValueError("A01 must not include added copy")

def pack(root, output):
    review = load_review(root)
    validate_design(root)
    facts = read_json(root / "product-facts.json")
    style = read_json(root / "style-lock.json")
    if not facts.get("product_name") or not facts.get("photos") or not style.get("verbatim_prompt_lock"):
        raise ValueError("Complete product facts/real photos and campaign style lock first")
    result = []
    hashes = set()
    for slot, entry in review["slots"].items():
        cur = entry["current"]
        blob, info = check_current(root, slot, cur)
        if not approved(cur, info):
            raise ValueError(f"{slot}: no approval for current bytes")
        if info["sha256"] in hashes:
            raise ValueError(f"{slot}: duplicate image bytes")
        hashes.add(info["sha256"])
        extension = ".png" if info["format"] == "PNG" else ".jpg"
        folder = {"A": "Main", "B": "Aplus-PC", "C": "Aplus-Mobile"}[slot[0]]
        result.append((f"{folder}/{slot}{extension}", blob))
    output = output.resolve()
    if output.suffix.lower() != ".zip" or output.exists():
        raise ValueError("Output must be a new .zip file")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Write temporary and validate archive before final file creation.
    with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".zip", delete=False) as f:
        tmp = Path(f.name)
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for name, blob in result:
                z.writestr(name, blob)
            for name in METADATA:
                z.write(root / name, f"QA/{name}")
        with zipfile.ZipFile(tmp) as z:
            if z.testzip() is not None or len(z.namelist()) != 25:
                raise ValueError("Archive verification failed")
        if output.exists():
            raise ValueError("Output already exists")
        tmp.rename(output)
    finally:
        tmp.unlink(missing_ok=True)
    print(f"Verified archive: 21 approved images + 4 metadata files: {output}")

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for command in ("init", "record", "approve", "status", "pack"):
        p = sub.add_parser(command)
        p.add_argument("project", type=Path)
        if command in ("record", "approve"):
            p.add_argument("slot", type=validate_id)
        if command == "record":
            p.add_argument("file")
            p.add_argument("--qa-note", required=True)
        elif command == "approve":
            p.add_argument("--evidence", required=True)
        elif command == "pack":
            p.add_argument("output", type=Path)
    a = ap.parse_args()
    root = a.project.resolve()
    try:
        if a.cmd == "init": initialize(root)
        elif a.cmd == "record": record(root, a.slot, a.file, a.qa_note)
        elif a.cmd == "approve": approve(root, a.slot, a.evidence)
        elif a.cmd == "status": status(root)
        elif a.cmd == "pack": pack(root, a.output)
    except (OSError, ValueError, KeyError, RuntimeError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)

if __name__ == "__main__":
    main()
