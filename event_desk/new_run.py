"""Start the desk on an empty database; the old one is archived, never deleted.

    python -m event_desk.new_run --practice-hkd=10000 --size-multiplier=5
        check everything and show what would happen (changes nothing)
    ... the same line plus --yes
        do it

Stop the desk first (worker AND API windows) and leave IB Gateway on: the account must hold no shares, which is read from
IBKR (read-only). Without --practice-hkd the new database uses the whole paper account.

An order the desk still counts as open stops the command. If IBKR's own order list shows it is gone, name it with
--gone-at-ibkr=<order ref>. Should such an order fill later after all, the desk locks new BUYs (UNKNOWN_DESK_EXECUTION).

Archive: data/desk/archive/<UTC time>/ (desk.db and paper_baseline.json). The drawdown stop then measures from the new
start. Prices, settings, .env and the STOP_ORDERS switch are not touched. See practice.py for the practice account.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import socket
import sys
from collections.abc import Callable
from pathlib import Path

from event_desk import backup, ibkr, lease, practice, settings
from event_desk import store as store_mod

LEASE_TTL_SECONDS = 600.0


class Refused(Exception):
    """The new run cannot start; nothing was changed."""


def _default_snapshot(cfg: dict) -> dict:
    port = int(cfg.get("execution", {}).get("port", ibkr.PAPER_PORT))
    return ibkr.snapshot(port, expected_account=settings.configured_paper_account(cfg) or None)


def _fx(snap: dict) -> str:
    info = snap.get("currency_info") or {}
    if info.get("base_currency") != "HKD":
        raise Refused("the IBKR account does not report HKD, so there is no HKD/USD rate for a HKD practice account")
    return str(info.get("fx_base_per_usd"))


def _build_run(store: store_mod.DeskStore, args, cfg: dict, snap: dict, now: dt.datetime, archive: Path) -> dict:
    held = [f"{p.get('symbol')} {p.get('quantity')}" for p in snap.get("positions") or [] if p.get("quantity")]
    if held:
        raise Refused(f"the IBKR account still holds {', '.join(held)}; sell first")
    gone = set(args.gone_at_ibkr or [])
    still_open = [o["order_ref"] for o in store.list_open_or_reconcile_orders() if o["order_ref"] not in gone]
    if still_open:
        raise Refused(
            "the desk still counts these orders as open: " + ", ".join(still_open)
            + ". If IBKR's order list shows they are gone, add --gone-at-ibkr=<order ref> for each"
        )
    old = store.get_desk_run()
    refs = [o["order_ref"] for o in store.list_orders(limit=1_000_000)]
    refs += (old.get("prior_order_refs") or []) if isinstance(old, dict) else []
    fees = cfg.get("profitability") or {}
    try:
        return practice.new_run(
            started_utc=now,
            archived_db=str(archive / "desk.db"),
            prior_order_refs=refs,
            start_hkd=args.practice_hkd,
            fx_hkd_per_usd=_fx(snap) if args.practice_hkd is not None else None,
            size_multiplier=args.size_multiplier,
            fee_per_share=fees.get("commission_estimate_per_share", 0.005),
            fee_per_order_min=fees.get("commission_estimate_per_order_min", 1.0),
        )
    except ValueError as exc:
        raise Refused(str(exc)) from exc


def _create(path: Path, run: dict) -> None:
    for p in (path, *backup._sidecars(path)):
        p.unlink(missing_ok=True)  # left over from an interrupted earlier attempt of this command
    with store_mod.DeskStore(path) as store:
        store.put_desk_run(run)


def _swap(db: Path, baseline: Path, archive: Path, run: dict) -> None:
    """Move the old files to the archive and the new database into place; on any error put the old files back."""
    fresh = db.with_name(db.name + ".new")
    _create(fresh, run)
    archive.mkdir(parents=True, exist_ok=False)
    moved: list[tuple[Path, Path]] = []
    try:
        for p in (db, *backup._sidecars(db), baseline):
            if p.exists():
                os.replace(p, archive / p.name)
                moved.append((p, archive / p.name))
        os.replace(fresh, db)
        if run["practice"]:
            start = {"net_liquidation": run["practice"]["start_usd"], "taken_utc": run["started_utc"]}
            baseline.write_text(json.dumps(start), encoding="utf-8")
    except BaseException:
        for orig, kept in reversed(moved):
            os.replace(kept, orig)
        for p in (fresh, *backup._sidecars(fresh)):
            p.unlink(missing_ok=True)
        archive.rmdir()
        raise


def _describe(run: dict, archive: Path, out: Callable[[str], None]) -> None:
    acct = run["practice"]
    out(f"Old database -> {archive}")
    if acct is None:
        out("New database: empty, trading the whole paper account")
        return
    out(f"New database: empty, practice account HKD {acct['start_hkd']} = USD {acct['start_usd']} (1 USD = {acct['fx_hkd_per_usd']} HKD)")
    out(f"BUY sizes: the AI's % x {acct['size_multiplier']}, within the existing limits")


def main(
    argv: list[str] | None = None,
    *,
    db_path: Path | None = None,
    baseline_path: Path | None = None,
    snapshot_fn: Callable[[], dict] | None = None,
    now: Callable[[], dt.datetime] = settings.utcnow,
    out: Callable[[str], None] = print,
) -> int:
    ap = argparse.ArgumentParser(prog="python -m event_desk.new_run", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--practice-hkd")
    ap.add_argument("--size-multiplier", default="1")
    ap.add_argument("--gone-at-ibkr", action="append", metavar="ORDER_REF")
    ap.add_argument("--yes", action="store_true")
    args = ap.parse_args(argv)
    db, baseline = Path(db_path or settings.DB_PATH), Path(baseline_path or ibkr.BASELINE)
    if not db.exists():
        out(f"Refused: no database at {db}")
        return 2
    cfg = settings.load()
    started = now()
    archive = db.parent / "archive" / started.strftime("%Y%m%dT%H%M%SZ")
    held: lease.Lease | None = None
    try:
        with store_mod.DeskStore(db) as store:
            try:
                held = store.acquire_worker_lease(
                    worker_instance_id=f"cli-new-run-{lease.new_instance_id()[:12]}",
                    ttl_seconds=LEASE_TTL_SECONDS,
                    now_utc=started,
                    pid=os.getpid(),
                    host=socket.gethostname(),
                )
            except lease.LeaseHeld as exc:
                raise Refused("the worker is running, or was closed less than 90 seconds ago; stop it, wait 90 seconds and try again") from exc
            try:
                snap = snapshot_fn() if snapshot_fn is not None else _default_snapshot(cfg)
            except ibkr.BrokerError as exc:
                raise Refused(f"cannot read the IBKR account: {exc}") from exc
            run = _build_run(store, args, cfg, snap, started, archive)
            _describe(run, archive, out)
            if not args.yes:
                out("Nothing was changed. Run the same line with --yes to do it.")
                return 0
        # the connection is closed before the files move (Windows cannot move an open database); the lease still stands
        try:
            _swap(db, baseline, archive, run)
        except OSError as exc:
            raise Refused(f"the database is still in use ({exc}); close the Desk API window too. Everything was put back") from exc
        held = None  # it belongs to the archived file now
    except Refused as exc:
        out(f"Refused: {exc}")
        return 2
    finally:
        if held is not None:
            with store_mod.DeskStore(db) as store:
                store.release_worker_lease(held, now_utc=now())
    out("Done. Start the desk with start_desk_all.bat.")
    return 0


if __name__ == "__main__":
    settings.load_local_env()
    sys.exit(main())
