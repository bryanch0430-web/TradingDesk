"""Download one public URL (no credentials) into data/raw/<relpath>, logging SHA-256 (R3, R4).

Usage: python -I scripts/fetch_raw.py <url> <relpath-under-data/raw> [purpose]
Prints only HTTP status, byte count and the saved path.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from s3 import audit, net  # noqa: E402


def main() -> None:
    url, rel = sys.argv[1], sys.argv[2]
    purpose = sys.argv[3] if len(sys.argv) > 3 else "fetch raw page"
    with audit.run(__file__, purpose=f"{purpose}: {audit.redact(url)}", date_range=None, symbols=[]) as rec:
        r = net.get(url)
        rec.result("http_status", r.status_code)
        if r.status_code != 200:
            print(f"HTTP {r.status_code}; not saved")
            raise SystemExit(1)
        p = audit.save_raw(r.content, rel, url)
        rec.add_output(p)
        print(f"HTTP {r.status_code}; {len(r.content)} bytes -> {p.relative_to(audit.paths.ROOT)}")


if __name__ == "__main__":
    main()
