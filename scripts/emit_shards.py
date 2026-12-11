#!/usr/bin/env python3
"""Rebuild data/shards/ from data/users.json for the Web site's progressive loading.

Pure standard library, self-contained on purpose: GitHub Actions only checks out
this repository, so it cannot see FurUp-App/scripts/sync_data.py.

The byte format is deliberately identical to sync_data.py:emit_shards():
  - creators_XX.json: CRLF + indent=2 + trailing CRLF
  - index.json:       LF (json.dumps via write_text)
  - order: followers DESC, empty uid dropped

Output is deterministic, so an unchanged users.json produces zero git diff and
never triggers an empty daily commit.

Usage:
    python scripts/emit_shards.py             # rebuild only when content changes
    python scripts/emit_shards.py --verify   # rebuild, then verify shard == users.json
    python scripts/emit_shards.py --force    # rewrite every shard even if identical
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE = ROOT / "data" / "users.json"
DEFAULT_OUT = ROOT / "data" / "shards"


def write_if_changed(path, payload):
    """Write only when bytes differ. Returns True when written."""
    if path.exists() and path.read_bytes() == payload:
        return False
    path.write_bytes(payload)
    return True


def emit(source, out, shard_size, force=False):
    raw = source.read_bytes()
    data = json.loads(raw.decode("utf-8-sig"))
    items = data.get("users", [])
    last_updated = data.get("meta", {}).get("lastUpdated", "")

    ordered = sorted(
        (u for u in items if str(u.get("uid", "") or "")),
        key=lambda u: int(u.get("followers") or 0),
        reverse=True,
    )
    chunks = [ordered[i:i + shard_size] for i in range(0, len(ordered), shard_size)]

    out.mkdir(parents=True, exist_ok=True)
    expected = {f"creators_{i:02d}.json" for i in range(len(chunks))}
    for old in out.glob("creators_*.json"):
        if old.name not in expected:
            old.unlink()
            print(f"  removed stale {old.name}")

    changed = 0
    for i, chunk in enumerate(chunks):
        payload = {
            "meta": {
                "lastUpdated": last_updated,
                "shard": i,
                "shardSize": shard_size,
                "totalUsers": len(ordered),
            },
            "users": chunk,
        }
        text = json.dumps(payload, ensure_ascii=False, indent=2).replace("\n", "\r\n")
        blob = text.encode("utf-8") + b"\r\n"
        if force or write_if_changed(out / f"creators_{i:02d}.json", blob):
            changed += 1

    index = {
        "count": len(chunks),
        "shardSize": shard_size,
        "totalUsers": len(ordered),
        "lastUpdated": last_updated,
    }
    index_blob = json.dumps(index, ensure_ascii=False, indent=2).encode("utf-8")
    if force or write_if_changed(out / "index.json", index_blob):
        changed += 1

    print(f"  shards: {len(chunks)} files x <= {shard_size} rows "
          f"({len(ordered):,} creators), {changed} files changed -> {out}")
    return ordered, chunks, last_updated


def verify(out, ordered, chunks, last_updated):
    """Re-read every shard from disk and compare field-by-field with users.json."""
    index = json.loads((out / "index.json").read_bytes().decode("utf-8-sig"))
    problems = []
    if index.get("count") != len(chunks):
        problems.append(f"index.count {index.get('count')} != {len(chunks)}")
    if index.get("totalUsers") != len(ordered):
        problems.append(f"index.totalUsers {index.get('totalUsers')} != {len(ordered)}")
    if index.get("lastUpdated") != last_updated:
        problems.append("index.lastUpdated mismatch")

    merged = []
    for i in range(index.get("count", 0)):
        shard = json.loads((out / f"creators_{i:02d}.json").read_bytes().decode("utf-8-sig"))
        rows = shard.get("users", [])
        if shard.get("meta", {}).get("shard") != i:
            problems.append(f"creators_{i:02d}.json meta.shard mismatch")
        merged.extend(rows)

    if len(merged) != len(ordered):
        problems.append(f"merged {len(merged)} != source {len(ordered)}")
    if len({str(u["uid"]) for u in merged}) != len(merged):
        problems.append("duplicate uid in shards")
    a = {str(u["uid"]): u for u in ordered}
    b = {str(u["uid"]): u for u in merged}
    diff = [uid for uid in a if a[uid] != b.get(uid)]
    if diff:
        problems.append(f"field-level differences: {len(diff)} (e.g. {diff[:3]})")
    if any(merged[i]["followers"] < merged[i + 1]["followers"]
           for i in range(len(merged) - 1)):
        problems.append("shards not in followers DESC order")

    return problems


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--shard-size", type=int, default=2000)
    ap.add_argument("--verify", action="store_true", help="also verify shards against users.json")
    ap.add_argument("--force", action="store_true", help="rewrite all shards even when identical")
    args = ap.parse_args()

    source, out = args.source.resolve(), args.out.resolve()
    if not source.is_file():
        print(f"users.json not found: {source}", file=sys.stderr)
        return 1

    print(f"source: {source}")
    ordered, chunks, last_updated = emit(source, out, args.shard_size, args.force)

    if args.verify:
        problems = verify(out, ordered, chunks, last_updated)
        if problems:
            for p in problems:
                print(f"  ! {p}", file=sys.stderr)
            return 1
        print(f"  verify: ok ({len(ordered):,} creators, field-level zero diff)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
