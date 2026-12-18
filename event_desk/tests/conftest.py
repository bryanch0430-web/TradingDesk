"""Hermetic defaults for the whole event_desk suite.

Every test runs with: live data/log paths redirected to tmp_path, every LLM / data-provider key removed from the
environment, the default real-broker factory disabled, and outbound sockets blocked. Tests that need something
different monkeypatch it themselves (their patches are applied after this fixture and win).
"""

from __future__ import annotations

import asyncio
import asyncio.proactor_events as _pe
import asyncio.selector_events as _se
import ipaddress
import socket

import pytest

from event_desk import analytics, book, ibkr, llm, news, settings, store
from event_desk.tests import phase4_fixture

_KEY_TUPLES = (
    *llm.ANTHROPIC_KEY_ENVS,
    *llm.POE_KEY_ENVS,
    *llm.DEEPSEEK_KEY_ENVS,
    *llm.QWEN_KEY_ENVS,
    *settings.KEY_ENVS,
    *settings.FINNHUB_KEY_ENVS,
    *settings.FRED_KEY_ENVS,
    *settings.ALPACA_KEY_ENVS,
    *settings.ALPACA_SECRET_ENVS,
    "DESK_DEEPSEEK_API_KEY",
    "DESK_QWEN_API_KEY",
    "DASHSCOPE_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    settings.ACCOUNT_ENV,
)

# Broker / desk service ports that must never be reachable from a test, even on loopback.
_FORBIDDEN_LOOPBACK_PORTS = {4001, 4002, 7496, 7497, 8001, 8002, 8003, 5173, 11434, 8000, 8080}


def _real_broker_disabled():
    raise RuntimeError("hermetic test: real IB factory is disabled; inject ib_factory= or an executor")


def _guard_address(address) -> None:
    if not isinstance(address, tuple) or not address:
        return  # AF_UNIX path etc.
    host, port = address[0], address[1] if len(address) > 1 else None
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = host in ("localhost",)
    # Loopback is allowed (asyncio's Windows socketpair connects over 127.0.0.1 on an ephemeral port) except
    # privileged ports and the broker / desk / dev-server ports.
    if not loopback or port is None or port < 1024 or port in _FORBIDDEN_LOOPBACK_PORTS:
        raise RuntimeError(f"hermetic test: outbound connection to {host}:{port} is blocked")


@pytest.fixture(autouse=True)
def _hermetic_desk(monkeypatch, tmp_path_factory):
    root = tmp_path_factory.mktemp("hermetic_desk")
    data = root / "data"
    logs = root / "logs"
    data.mkdir()
    logs.mkdir()

    # settings paths (read at call time through the module attribute)
    for name, value in {
        "DATA": data,
        "LOGS": logs,
        "PRICES": data / "prices",
        "INTRADAY_PRICES": data / "intraday",
        "NEWS": data / "news",
        "DECISIONS": data / "decisions",
        "REPORTS": data / "reports",
        "HOLDINGS": data / "holdings.csv",
        "DB_PATH": data / "desk.db",
        "ENV_FILE": data / ".env",
        "RUN_LOG": logs / "run_log.jsonl",
    }.items():
        monkeypatch.setattr(settings, name, value)

    # ibkr kill switch / ledger / baseline
    monkeypatch.setattr(ibkr, "KILL_SWITCH", data / "STOP_ORDERS")
    monkeypatch.setattr(ibkr, "LEDGER", data / "orders.jsonl")
    monkeypatch.setattr(ibkr, "BASELINE", data / "paper_baseline.json")

    # import-time bound paths in other modules
    monkeypatch.setattr(news, "STORE", data / "news" / "news.jsonl")
    monkeypatch.setattr(analytics, "CACHE_FILE", data / "signal_stats_cache.json")
    monkeypatch.setattr(store.DeskStore.__init__, "__defaults__", (data / "desk.db",))
    monkeypatch.setattr(book.load_holdings, "__defaults__", (data / "holdings.csv",))
    monkeypatch.setattr(store.DeskStore.migrate_legacy_files, "__defaults__", (data,))

    # keys
    for k in _KEY_TUPLES:
        monkeypatch.delenv(k, raising=False)

    # real broker
    monkeypatch.setattr(ibkr, "_default_factory", _real_broker_disabled)

    # Phase 4 wave 2: loose BUY caps sections for every test that loads desk.toml (they replace the shipped sections,
    # whose real numbers would change pre-wave-2 test quantities); see tests/phase4_fixture.py
    monkeypatch.setattr(settings, "load", phase4_fixture.loading_with_loose_buy_caps(phase4_fixture.REAL_SETTINGS_LOAD))

    # network
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def guarded_connect(self, address):
        _guard_address(address)
        return real_connect(self, address)

    def guarded_connect_ex(self, address):
        _guard_address(address)
        return real_connect_ex(self, address)

    def guarded_create_connection(address, *a, **k):
        _guard_address(address)
        raise RuntimeError(f"hermetic test: create_connection to {address} is blocked")

    real_create = asyncio.BaseEventLoop.create_connection

    async def guarded_loop_create_connection(self, protocol_factory, host=None, port=None, *a, **k):
        if k.get("sock") is None:
            _guard_address((host, port))
        return await real_create(self, protocol_factory, host, port, *a, **k)

    def _wrap_sock_connect(orig):
        async def guarded(self, sock, address):
            _guard_address(address)
            return await orig(self, sock, address)

        return guarded

    monkeypatch.setattr(asyncio.BaseEventLoop, "create_connection", guarded_loop_create_connection)
    monkeypatch.setattr(_se.BaseSelectorEventLoop, "sock_connect", _wrap_sock_connect(_se.BaseSelectorEventLoop.sock_connect))
    monkeypatch.setattr(_pe.BaseProactorEventLoop, "sock_connect", _wrap_sock_connect(_pe.BaseProactorEventLoop.sock_connect))
    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guarded_connect_ex)
    monkeypatch.setattr(socket, "create_connection", guarded_create_connection)
    yield
