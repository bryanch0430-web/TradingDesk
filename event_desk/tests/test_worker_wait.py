"""A worker started right after the old one was closed waits for the old lease to run out instead of exiting."""

from __future__ import annotations

import datetime as dt

import pytest

from event_desk import lease
from event_desk import store as store_mod
from event_desk.tests import test_phase1_lease_gate as lg


def _setup(store, tmp_path, clock):
    old = lg._worker(store, lg._cfg(), clock, lg._FakeExecutor(clock), tmp_path)
    old.acquire_lease()  # then its window is closed: never released, never renewed again
    return lg._worker(store, lg._cfg(), clock, lg._FakeExecutor(clock), tmp_path)


def test_waits_for_a_dead_workers_lease_then_starts(tmp_path):
    clock = lg._Clock(lg.NOW)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        w = _setup(store, tmp_path, clock)
        slept = []

        def sleep(s):
            slept.append(s)
            clock.now += dt.timedelta(seconds=s)

        w.wait_for_lease(sleep_fn=sleep)
        assert w.active_lease is not None and w.active_lease.lease_generation == 2
        assert 80 <= sum(slept) <= 100


def test_a_live_worker_is_noticed_quickly_and_never_taken_over(tmp_path):
    clock = lg._Clock(lg.NOW)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        live = lg._worker(store, lg._cfg(), clock, lg._FakeExecutor(clock), tmp_path)
        live.acquire_lease()
        w = lg._worker(store, lg._cfg(), clock, lg._FakeExecutor(clock), tmp_path)
        slept = []

        def sleep(s):
            slept.append(s)
            clock.now += dt.timedelta(seconds=s)
            live.renew_lease()

        with pytest.raises(lease.LeaseHeld):
            w.wait_for_lease(sleep_fn=sleep)
        assert w.active_lease is None and sum(slept) <= 30
        live.assert_lease_held()


def test_no_wait_when_nothing_holds_the_lease(tmp_path):
    clock = lg._Clock(lg.NOW)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        w = lg._worker(store, lg._cfg(), clock, lg._FakeExecutor(clock), tmp_path)
        w.wait_for_lease(sleep_fn=lambda _s: pytest.fail("slept"))
        assert w.active_lease is not None


def test_the_running_worker_uses_the_wait_but_a_single_pass_does_not(tmp_path, monkeypatch):
    clock = lg._Clock(lg.NOW)
    with store_mod.DeskStore(tmp_path / "desk.db") as store:
        w = _setup(store, tmp_path, clock)

        class Reached(Exception):
            pass

        def wait(**_k):
            raise Reached

        monkeypatch.setattr(w, "wait_for_lease", wait)
        with pytest.raises(Reached):
            w.run_forever(once=False, no_submit=True, sleep_fn=lambda _s: None)
        with pytest.raises(lease.LeaseHeld):
            w.run_forever(once=True, no_submit=True)
