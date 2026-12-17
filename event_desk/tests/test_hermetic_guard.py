"""The conftest hermetic fixture really blocks the live broker, live paths and real keys."""

from __future__ import annotations

import asyncio
import os
import socket
from pathlib import Path

import pytest

from event_desk import ibkr, llm, settings


def test_public_ip_connect_blocked():
    s = socket.socket()
    try:
        with pytest.raises(RuntimeError, match="blocked"):
            s.connect(("8.8.8.8", 443))
    finally:
        s.close()


def test_gateway_port_blocked_sync():
    s = socket.socket()
    try:
        with pytest.raises(RuntimeError, match="blocked"):
            s.connect(("127.0.0.1", 4002))
    finally:
        s.close()


def test_gateway_port_blocked_asyncio():
    async def go():
        await asyncio.get_running_loop().create_connection(asyncio.Protocol, "127.0.0.1", 4002)

    with pytest.raises(RuntimeError, match="blocked"):
        asyncio.run(go())


def test_default_broker_factory_disabled():
    with pytest.raises(RuntimeError, match="hermetic"):
        ibkr._default_factory()


def test_paths_are_temporary():
    live = Path(settings.ROOT) / "data" / "desk"
    for p in (settings.DB_PATH, ibkr.KILL_SWITCH, ibkr.LEDGER, ibkr.BASELINE):
        assert live not in Path(p).parents


def test_llm_keys_absent():
    for k in (*llm.DEEPSEEK_KEY_ENVS, *llm.QWEN_KEY_ENVS, *llm.ANTHROPIC_KEY_ENVS, *llm.POE_KEY_ENVS):
        assert k not in os.environ
