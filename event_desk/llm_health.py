"""LLM node health and the research-mode fallback chain (Phase 4 item 4).

`llm.make_caller(..., failover_classes=RESEARCH_FAILOVER)` routes through `run_chain` here. The default caller
(no `failover_classes`, or `{QUOTA}`) keeps the `main` behaviour in `llm.py` and never reads this module's
health state, so the BUY risk reviewer still fails closed on every non-quota error.

Rules (rulings R7 + fix round 1):
- research mode never refuses a call `main` would have attempted: a node in cool-down is only moved to a
  last-resort pass (after the healthy nodes, soonest-expiring TRANSIENT/QUOTA first, then AUTH/MODEL_MISSING),
  so `LLMUnavailable` is raised only after every configured node was attempted in this call or the budget is
  spent; a single-node chain always attempts, like `main`;
- classification uses the HTTP status / exception type first; provider text only to confirm a 403/404/400
  class, for quota wording (parity with `main`) and for exact claude CLI messages; a successful reply is never
  classified by its text (an empty reply is TRANSIENT for that call only, with no state write);
- one wall-clock budget per chain call (default 150 s, checked before each attempt; each attempt's timeout is
  clipped to what is left; no attempt starts with less than `chain_min_attempt_seconds` left);
- quota-worded errors write `llm._COOLDOWN_UNTIL` as `main` does: not on the last node of `main`'s own order
  (nodes outside the quota cool-down in configured order, then quota-cooled nodes; health state ignored), and
  quota-cooled nodes are tried in configured order, so a sequence of calls whose only failures are quota errors
  leaves exactly the map `main` would;
- health state is keyed by (node, routed model) and guarded by a `threading.Lock`;
- logs and exception text name nodes and error classes only (never provider text, bodies or key values).
KNOWN LIMIT: when research mode fails over on a non-quota error it calls nodes `main` would not have called (and
health ordering skips nodes `main` would have called), so the quota cool-down map can legitimately differ from
`main`'s afterwards. The default-mode BUY risk reviewer reads that shared map, so it may start on (and be served
by) a different configured node than on `main`. Each reviewer call still fails closed on its own node: a
timeout / auth / 404 there re-raises and the BUY becomes HOLD (pinned by a test).

Nothing here imports `llm` (the quota predicate and the node list are passed in).
"""

from __future__ import annotations

import json
import logging
import re
import socket
import subprocess
import threading
import urllib.error
from dataclasses import dataclass
from typing import Callable

logger = logging.getLogger(__name__)

AUTH = "AUTH"
MODEL_MISSING = "MODEL_MISSING"
QUOTA = "QUOTA"
TRANSIENT = "TRANSIENT"
UNCONFIGURED = "UNCONFIGURED"  # keyless node (skipped) or the CLI missing from PATH (dead node)
OTHER = "OTHER"
# reasons recorded in `attempts` for a node that was not called
COOLDOWN = "COOLDOWN"
BUDGET = "BUDGET"

MAIN_FAILOVER = frozenset({QUOTA})
RESEARCH_FAILOVER = frozenset({AUTH, MODEL_MISSING, QUOTA, TRANSIENT, UNCONFIGURED})
KNOWN_CLASSES = frozenset({AUTH, MODEL_MISSING, QUOTA, TRANSIENT, UNCONFIGURED})

# "model" tied to the not-found phrase, and not part of a URL path ("/v1/model not found") or a parameter name
_MODEL_MISSING_RE = re.compile(
    r"(?<![/\w])model\b[^.\n/]{0,60}?(?:not\s+(?:be\s+)?found|does\s*n[o']t\s+exist|not\s+exist|is\s+not\s+available|not\s+supported\s+by)|"
    r"(?<![/\w])model[_\s-]+not[_\s-]+(?:found|exist)|\b(?:unknown|invalid|no\s+such)[_\s-]+model\b(?![_\s-]+param)",
    re.I,
)
_HTML_RE = re.compile(r"^HTTP \d{3}:\s*(?:<!doctype|<html|<head|<body|<\?xml)", re.I)
_HTTP_AUTH_RE = re.compile(
    r"(?:invalid|incorrect|missing|expired|revoked)[\s_-]+(?:x-)?api[\s_-]*key|unauthori[sz]ed|"
    r"authentication[\s_-]+(?:failed|failure|error|required)|invalid[\s_-]+(?:access[\s_-]+)?token",
    re.I,
)
# exact claude CLI login / key messages only (never generic words that the model itself may write)
_CLI_AUTH_RE = re.compile(r"(?:Invalid API key|Not logged in)\s*[·\-–]\s*Please run /login|OAuth token has expired", re.I)
_CLI_PREFIXES = ("claude exited", "claude reported an error")
_CLI_AUTH_STREAMS = ("stderr", "result")  # never stdout: it may carry the model's own words
_CLI_NOT_ON_PATH = "the `claude` command is not on PATH"
_HTTP_TEXT_RE = re.compile(r"^HTTP (\d{3}):")


class LLMUnavailable(RuntimeError):
    """Every node of the chain was attempted (or skipped as keyless) and failed, or the call's budget was spent.

    `.attempts` = [(node, class)]; `.budget_spent` is True when too little budget was left for another attempt."""

    def __init__(self, attempts: list[tuple[str, str]], *, budget_spent: bool = False):
        self.attempts = list(attempts)
        self.budget_spent = budget_spent
        why = "time budget spent" if budget_spent else "no node answered"
        super().__init__(f"LLM chain unavailable ({why}); attempts={self.attempts}")


# ---------------------------------------------------------------- tagged errors (type and text stay RuntimeError)


def http_error(message: str, status: int) -> RuntimeError:
    exc = RuntimeError(message)
    exc.llm_status = int(status)  # type: ignore[attr-defined]
    return exc


def transport_error(message: str, kind: str) -> RuntimeError:
    exc = RuntimeError(message)
    exc.llm_transport = str(kind)  # type: ignore[attr-defined]
    return exc


def bad_reply_error(message: str) -> RuntimeError:
    exc = RuntimeError(message)
    exc.llm_bad_reply = True  # type: ignore[attr-defined]
    return exc


def cli_error(message: str, stream: str) -> RuntimeError:
    """A claude CLI failure tagged with the stream its text came from: "stderr", "stdout" or "result"."""
    exc = RuntimeError(message)
    exc.llm_cli_stream = str(stream)  # type: ignore[attr-defined]
    return exc


def _quota(exc: BaseException, quota_pred) -> bool:
    return bool(quota_pred is not None and quota_pred(exc))


def classify(exc: BaseException, quota_pred: Callable[[BaseException], bool] | None = None) -> str:
    """Map a node failure to AUTH / MODEL_MISSING / QUOTA / TRANSIENT / UNCONFIGURED / OTHER."""
    status = getattr(exc, "llm_status", None)
    if status is None and isinstance(exc, urllib.error.HTTPError):
        status = exc.code
    if status is None and type(exc) is RuntimeError:
        m = _HTTP_TEXT_RE.match(str(exc))
        status = int(m.group(1)) if m else None
    if isinstance(status, int):
        text = str(exc)  # an error body, never a successful reply
        if status in (402, 429, 529):
            return QUOTA
        if status == 408 or 500 <= status <= 599:
            return TRANSIENT
        if status in (401, 403):
            if _quota(exc, quota_pred):
                return QUOTA
            if status == 403 and _HTML_RE.search(text):
                return TRANSIENT  # a WAF / proxy HTML page, whatever words it contains
            if status == 401 or _HTTP_AUTH_RE.search(text):
                return AUTH
            return TRANSIENT  # e.g. a WAF / region page: short skip, not a 1 h disable
        if status == 404:
            return MODEL_MISSING if _MODEL_MISSING_RE.search(text) else TRANSIENT
        if status == 400 and _MODEL_MISSING_RE.search(text):
            return MODEL_MISSING
        # parity with `main`: any error text `main` fails over on still fails over
        return QUOTA if _quota(exc, quota_pred) else OTHER
    if getattr(exc, "llm_transport", None) or getattr(exc, "llm_bad_reply", False):
        return TRANSIENT
    if isinstance(exc, (subprocess.TimeoutExpired, TimeoutError, socket.timeout, urllib.error.URLError, ConnectionError, json.JSONDecodeError)):
        return TRANSIENT
    if isinstance(exc, OSError):
        return TRANSIENT
    if isinstance(exc, RuntimeError):  # status-less text, e.g. the claude CLI
        text = str(exc)
        if text.startswith(_CLI_NOT_ON_PATH):
            return UNCONFIGURED
        if _quota(exc, quota_pred):
            return QUOTA
        if text.startswith(_CLI_PREFIXES):
            stream = getattr(exc, "llm_cli_stream", None)
            if stream is None and text.startswith("claude reported an error"):
                stream = "result"  # this text only comes from the CLI's is_error result
            return AUTH if stream in _CLI_AUTH_STREAMS and _CLI_AUTH_RE.search(text) else TRANSIENT
    return OTHER


# ---------------------------------------------------------------- config


@dataclass(frozen=True)
class ChainConfig:
    node_timeout_s: int = 120
    budget_s: float = 150.0
    min_attempt_s: float = 10.0
    quota_s: float = 300.0
    auth_s: float = 3600.0
    model_missing_s: float = 3600.0
    transient_s: float = 60.0


def _num(v, default: float, lo: float, hi: float) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError, OverflowError):
        return default
    if x != x:  # NaN
        return default
    return max(lo, min(hi, x))


def load_config(lcfg: dict | None) -> ChainConfig:
    """Read the chain keys from the parsed `[llm]` table; a missing or unreadable value uses the default."""
    c = lcfg if isinstance(lcfg, dict) else {}
    d = ChainConfig()
    node_timeout = int(_num(c.get("timeout_seconds"), d.node_timeout_s, 1, 3600))
    min_attempt = _num(c.get("chain_min_attempt_seconds"), d.min_attempt_s, 1, 600)
    return ChainConfig(
        node_timeout_s=node_timeout,
        budget_s=_num(c.get("chain_total_timeout_seconds"), d.budget_s, min_attempt, 3600),
        min_attempt_s=min_attempt,
        quota_s=_num(c.get("fallback_cooldown_seconds"), d.quota_s, 0, 86400),
        auth_s=_num(c.get("node_auth_disable_seconds"), d.auth_s, 0, 86400),
        model_missing_s=_num(c.get("node_model_missing_disable_seconds"), d.model_missing_s, 0, 86400),
        transient_s=_num(c.get("node_transient_skip_seconds"), d.transient_s, 0, 86400),
    )


def validate_failover_classes(classes) -> frozenset[str]:
    """A caller's fail-over set must include QUOTA (`main` always fails over on quota) and only known classes."""
    fc = frozenset(classes)
    if QUOTA not in fc:
        raise ValueError("failover_classes must include QUOTA (main always fails over on quota errors)")
    unknown = fc - KNOWN_CLASSES
    if unknown:
        raise ValueError(f"unknown failover classes: {sorted(unknown)}")
    return fc


# ---------------------------------------------------------------- health state


class NodeHealth:
    """In-process health per (node, model): key -> [error class, until, probing]. Every access holds `lock`."""

    def __init__(self):
        self.lock = threading.Lock()
        self._state: dict[tuple[str, str], list] = {}

    def admit(self, key: tuple[str, str], now: float, hold: float) -> bool:
        """True if the node is preferred now. An expired entry is claimed for one probe (single flight)."""
        with self.lock:
            st = self._state.get(key)
            if st is None:
                return True
            if now < st[1]:
                return False
            st[1] = now + max(0.0, hold)
            st[2] = True
            return True

    def peek(self, key: tuple[str, str]) -> tuple[str, float] | None:
        with self.lock:
            st = self._state.get(key)
            return (st[0], st[1]) if st is not None else None

    def release(self, key: tuple[str, str], now: float) -> None:
        """Undo a probe claim (the call ended without a health verdict): leave the entry expired."""
        with self.lock:
            st = self._state.get(key)
            if st is not None and st[2]:
                st[1] = now
                st[2] = False

    def mark_failed(self, key: tuple[str, str], cls: str, until: float) -> bool:
        """Record a disable; return True when this is a new disable (log once), False if already disabled."""
        with self.lock:
            st = self._state.get(key)
            first = st is None or bool(st[2])
            self._state[key] = [cls, float(until), False]
            return first

    def mark_ok(self, key: tuple[str, str]) -> bool:
        """Clear the node; return True if it had been disabled (recovery)."""
        with self.lock:
            return self._state.pop(key, None) is not None

    def snapshot(self) -> dict[tuple[str, str], tuple[str, float]]:
        with self.lock:
            return {k: (v[0], v[1]) for k, v in self._state.items()}

    def reset(self) -> None:
        with self.lock:
            self._state.clear()


HEALTH = NodeHealth()


def reset() -> None:
    HEALTH.reset()


# ---------------------------------------------------------------- chain runner


@dataclass(frozen=True)
class ChainNode:
    name: str
    model_key: str  # the routed model override ("" = the node's configured model)
    build: Callable[[int], Callable[[str, str], dict]]  # timeout -> (system, user) -> reply
    available: bool = True


# last-resort pass: quota-cooled nodes first in configured order (as `main`), then health-cooled TRANSIENT, then
# AUTH / MODEL_MISSING / UNCONFIGURED, each by soonest expiry
_LAST_RESORT_RANK = {TRANSIENT: 1}  # everything else ranks 2


def run_chain(
    nodes: list[ChainNode],
    system: str,
    user: str,
    *,
    cfg: ChainConfig,
    failover_classes: frozenset[str],
    clock: Callable[[], float],
    quota_until: dict[str, float],
    quota_lock,
    quota_pred: Callable[[BaseException], bool] | None = None,
    health: NodeHealth | None = None,
) -> dict:
    """Try the nodes (healthy first, then a last-resort pass over cooled-down ones); return the first reply plus
    `node` and `failover` keys, or raise LLMUnavailable. An error outside `failover_classes` is re-raised unchanged
    with `.llm_attempts` attached. `quota_until`/`quota_lock` are `llm`'s shared quota cool-down (as on `main`)."""
    h = health or HEALTH
    start = clock()
    attempts: list[tuple[str, str]] = []
    durations = {AUTH: cfg.auth_s, MODEL_MISSING: cfg.model_missing_s, UNCONFIGURED: cfg.auth_s, TRANSIENT: cfg.transient_s}

    def remaining() -> float:
        return cfg.budget_s - (clock() - start)

    # Plan the order once, like `main` (`active + skipped`): preferred nodes, then the last-resort pass.
    now = clock()
    hold = float(min(cfg.node_timeout_s, cfg.budget_s))
    preferred: list[ChainNode] = []
    last_resort: list[tuple[int, float, int, ChainNode]] = []
    main_active: list[str] = []
    main_cooled: list[str] = []
    for idx, node in enumerate(nodes):
        with quota_lock:
            in_quota = now < quota_until.get(node.name, 0.0)
        (main_cooled if in_quota else main_active).append(node.name)
        if not node.available:
            attempts.append((node.name, UNCONFIGURED))
            continue
        if in_quota:
            last_resort.append((0, float(idx), idx, node))
            continue
        st = h.peek((node.name, node.model_key))
        if st is None or st[1] <= now:
            preferred.append(node)
        else:
            last_resort.append((_LAST_RESORT_RANK.get(st[0], 2), st[1], idx, node))
    ordered = preferred + [n for *_, n in sorted(last_resort, key=lambda x: (x[0], x[1], x[2]))]
    n_preferred = len(preferred)
    main_order = main_active + main_cooled  # `main`'s `active + skipped`, health ignored
    main_last = main_order[-1] if main_order else None
    deferred: set[int] = set()

    i = -1
    while i + 1 < len(ordered):
        i += 1
        node = ordered[i]
        key = (node.name, node.model_key)
        rem = remaining()
        if rem < cfg.min_attempt_s:
            attempts.extend((n.name, BUDGET) for n in ordered[i:])
            logger.error("LLM chain budget spent: attempts=%s", attempts)
            raise LLMUnavailable(attempts, budget_spent=True)
        claimed = False
        if i < n_preferred and h.peek(key) is not None:
            # an expired entry: claim the single probe; if another caller holds it, try this node last instead
            if h.admit(key, clock(), hold=hold):
                claimed = True
            elif id(node) not in deferred:
                deferred.add(id(node))
                ordered.append(node)
                continue
        timeout = max(1, int(min(cfg.node_timeout_s, rem)))
        clipped = timeout < cfg.node_timeout_s
        is_last = node.name == main_last  # `main` writes no quota cool-down for its last node
        try:
            res = node.build(timeout)(system, user)
        except Exception as exc:
            cls = classify(exc, quota_pred)
            t = clock()
            if cls not in failover_classes:
                if claimed:
                    h.release(key, t)
                try:
                    exc.llm_attempts = [*attempts, (node.name, cls)]  # type: ignore[attr-defined]
                except AttributeError:
                    pass
                logger.warning("LLM node %s failed: class=%s (not failed over)", node.name, cls)
                raise
            attempts.append((node.name, cls))
            # `main` parity: a quota-worded failure that is not the last node of the order starts the shared
            # quota cool-down (`main` re-raises on the last node without writing it)
            quota_worded = _quota(exc, quota_pred) if quota_pred is not None else cls == QUOTA
            if quota_worded and not is_last and cfg.quota_s > 0:
                with quota_lock:
                    quota_until[node.name] = t + cfg.quota_s
            if cls == QUOTA or (cls == TRANSIENT and clipped):
                # QUOTA lives only in the shared quota cool-down; a budget-clipped timeout says nothing about
                # the node's health
                if claimed:
                    h.release(key, t)
                secs = cfg.quota_s if cls == QUOTA and not is_last else 0.0
                first = True
            else:
                secs = durations.get(cls, cfg.transient_s)
                first = h.mark_failed(key, cls, t + secs)
            if first:
                logger.warning("LLM node %s failed: class=%s; skipped for %ds", node.name, cls, int(secs))
            continue
        if isinstance(res, dict) and not str(res.get("text") or "").strip():
            # an empty / think-only reply: fail over for this call only, no health write
            attempts.append((node.name, TRANSIENT))
            if claimed:
                h.release(key, clock())
            logger.warning("LLM node %s failed: class=%s (empty reply)", node.name, TRANSIENT)
            continue
        if h.mark_ok(key):
            logger.info("LLM node %s recovered", node.name)
        with quota_lock:
            quota_until.pop(node.name, None)
        if isinstance(res, dict):
            return {**res, "node": node.name, "failover": list(attempts)}
        return res
    spent = remaining() < cfg.min_attempt_s
    logger.error("LLM chain exhausted: attempts=%s", attempts)
    raise LLMUnavailable(attempts, budget_spent=spent)
