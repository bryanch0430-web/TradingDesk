"""Ingest files the user downloaded with a browser (BLS archive pages, Stooq CSV).

Copies each file from data/raw/{calendar,daily}/inbox/ into data/raw/ with SHA-256 + time (R4),
labelled "user browser download". Inbox files are left in place (never deleted).
Checks only file type / header shape; prints no prices.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from s3 import audit, paths  # noqa: E402

EXPECTED = {
    "calendar": {"bls_archive_cpi.htm": "cpi", "bls_archive_empsit.htm": "empsit"},
    "daily": {"stooq_QQQ_US_1d.csv": "stooq"},
}


def check(kind: str, data: bytes) -> str:
    head = data[:4000].decode("utf-8", "replace").lower()
    if kind in ("cpi", "empsit"):
        ok = "<html" in head or "<!doctype html" in head
        return "OK_HTML" if ok and b"news.release" in data else "SUSPECT_NOT_ARCHIVE_PAGE"
    first = head.splitlines()[0] if head else ""
    return "OK_CSV" if first.startswith("date,open,high,low,close") else f"SUSPECT_HEADER:{first[:40]}"


def main() -> None:
    with audit.run(
        __file__,
        purpose="ingest user browser downloads from inbox",
        date_range=None,
        symbols=["QQQ"],
        notes="copy + hash only; no values computed",
    ) as rec:
        found = 0
        for sub, names in EXPECTED.items():
            inbox = paths.RAW / sub / "inbox"
            for f in sorted(inbox.glob("*")):
                if not f.is_file():
                    continue
                target = names.get(f.name)
                if target is None:
                    print(f"skip (unexpected name): {sub}/inbox/{f.name}")
                    rec.result(f"skipped:{f.name}", "unexpected name")
                    continue
                data = f.read_bytes()
                status = check(target, data)
                p = audit.save_raw(data, f"{sub}/{f.name}", f"user browser download (inbox file {f.name})")
                rec.add_output(p)
                rec.result(f.name, {"bytes": len(data), "check": status})
                print(f"{sub}/{f.name}: {len(data)} bytes, {status} -> {p.relative_to(paths.ROOT)}")
                found += 1
        if found == 0:
            print("inbox empty: nothing ingested")
        rec.result("files_ingested", found)


if __name__ == "__main__":
    main()
