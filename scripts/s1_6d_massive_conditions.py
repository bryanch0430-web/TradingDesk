"""Official-price source research: fetch Massive's trade-condition reference table once
(/v3/reference/conditions, documented as included in all plans). Reference data only; no prices.
Key from env var MASSIVE_API_KEY (never printed). Raw response saved with SHA-256.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from s3 import audit, net  # noqa: E402

URL = "https://api.massive.com/v3/reference/conditions"
WANT = {"Q", "M", "O", "6", "X", "5"}


def main() -> None:
    with audit.run(
        __file__,
        purpose="official price source research: Massive trade-condition reference table",
        date_range=None,
        symbols=[],
        notes="reference metadata only; one request",
    ) as rec:
        r = net.get(
            URL,
            params={"asset_class": "stocks", "data_type": "trade", "limit": 1000},
            headers={"Authorization": f"Bearer {net.env_key('MASSIVE_API_KEY')}"},
        )
        p = audit.save_raw(r.content, "official_price/massive_reference_conditions_stocks_trade.json", URL)
        rec.add_output(p)
        res = r.json().get("results", [])
        rows = []
        for c in res:
            sip = c.get("sip_mapping") or {}
            if WANT & {str(v) for v in sip.values()} or c.get("id") in {8, 9, 15, 16, 17, 19, 25}:
                ur = (c.get("update_rules") or {}).get("consolidated") or {}
                rows.append(
                    {
                        "id": c.get("id"),
                        "name": c.get("name"),
                        "sip_mapping": sip,
                        "consolidated_updates_open_close": ur.get("updates_open_close"),
                        "consolidated_updates_high_low": ur.get("updates_high_low"),
                    }
                )
        rec.result("n_conditions", len(res))
        rec.result("auction_related", rows)
        print(json.dumps({"status": r.status_code, "n": len(res), "auction_related": rows}, indent=1))


if __name__ == "__main__":
    main()
