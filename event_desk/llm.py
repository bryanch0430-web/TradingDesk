"""Model plumbing: parse and validate the model's decision object, and call the local `claude` CLI.

The model decides freely (no fixed strategy); this module only fixes the output format and its limits.
The agent loop that uses it is event_desk/agent.py. Nothing here can reach a broker.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request

from event_desk import llm_health
from event_desk.llm_health import RESEARCH_FAILOVER, LLMUnavailable  # noqa: F401 - re-exported

logger = logging.getLogger(__name__)

ACTIONS = ("BUY", "SELL", "HOLD")
PLAYBOOKS = ("NEWS_MOMENTUM", "TREND_PULLBACK", "WATCH_CONFIRM", "NONE")  # entry playbook tag (prompt v3.1); a label only
OUTCOMES = ("OK", "HOLD", "INSUFFICIENT_DATA", "STALE_DATA")
MAX_TOTAL_BUY_PCT = 100  # an account cannot allocate more than it has
PLAN_FIELDS = ("new_holding_days", "new_stop_pct")  # = plan_update.PLAN_FIELDS (llm.py imports no desk module)
PLAN_FIELD_INVALID = "<invalid>"  # what a raw plan field that is not a small JSON scalar is stored as
PLAN_FIELD_MAX_CHARS = 40


def _plan_field_raw(value: object) -> object:
    """A raw new_holding_days / new_stop_pct kept as sent when it is None, a bool, an int, a finite float or a str of at
    most PLAN_FIELD_MAX_CHARS characters; anything else (NaN, infinity, a container, a longer string, another type) is
    replaced by PLAN_FIELD_INVALID. plan_update still refuses that field (a str is never a valid value); nothing
    unbounded or non-JSON is stored."""
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else PLAN_FIELD_INVALID
    if isinstance(value, str) and len(value) <= PLAN_FIELD_MAX_CHARS:
        return value
    return PLAN_FIELD_INVALID


_SECRET_ENV = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD)", re.I)
# key / token shapes masked before an error text reaches a log line (provider calls already drop their own key)
_SECRET_TEXT_RE = re.compile(r"sk-[A-Za-z0-9_\-]{8,}|(?i:bearer)\s+\S+|(?i:(?:api[_-]?key|token|secret|password))\s*[=:]\s*\S+")
ERROR_LOG_MAX_CHARS = 300


def error_text_for_log(exc: BaseException) -> str:
    """One log-safe line for a failed model call: type, then the message with key/token shapes masked, capped.

    A subprocess timeout names only its limit: its str() is the whole command line, system prompt included."""
    if isinstance(exc, subprocess.TimeoutExpired):
        return f"{type(exc).__name__}: timed out after {exc.timeout}s"
    msg = " ".join(str(exc).split())
    msg = _SECRET_TEXT_RE.sub("<redacted>", msg)
    if len(msg) > ERROR_LOG_MAX_CHARS:
        msg = msg[:ERROR_LOG_MAX_CHARS] + "..."
    return f"{type(exc).__name__}: {msg}" if msg else type(exc).__name__


_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_QUOTA_ERR_RE = re.compile(
    r"(?:http\s*(?:402|429|529)\b|rate\s*limit|usage\s*limit|hit\s+your\s+limit|"
    r"limit\s+reached|credit\s+balance|insufficient[_\s]+(?:quota|balance)|"
    r"out\s+of\s+tokens|token\s+limit|too\s+many\s+requests|overloaded|\bquota\b)",
    re.IGNORECASE,
)

ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"
DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-4-5"
POE_URL = "https://api.poe.com/v1/chat/completions"
DEFAULT_POE_MODEL = "Claude-Sonnet-4.5"
DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"
DEFAULT_DEEPSEEK_MODEL = "deepseek-chat"
QWEN_URL = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions"
DEFAULT_QWEN_MODEL = "qwen-plus"

ANTHROPIC_KEY_ENVS = ("DESK_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY")
POE_KEY_ENVS = ("DESK_POE_API_KEY", "POE_API_KEY")
DEEPSEEK_KEY_ENVS = ("DESK_DEEPSEEK_API_KEY", "DEEPSEEK_API_KEY")
QWEN_KEY_ENVS = ("DESK_QWEN_API_KEY", "QWEN_API_KEY", "DASHSCOPE_API_KEY")
DEFAULT_FALLBACK_PROVIDERS = ("deepseek_api", "qwen_api", "poe_api")
MAX_HTTP_BYTES = 2_000_000

_COOLDOWN_LOCK = threading.RLock()
_COOLDOWN_UNTIL: dict[str, float] = {}


def clear_cooldowns() -> None:
    """Clear provider rate/quota cooldown timers (useful for tests)."""
    with _COOLDOWN_LOCK:
        _COOLDOWN_UNTIL.clear()
    llm_health.reset()


def _strip_think_tags(text: str) -> str:
    return _THINK_RE.sub("", text or "").strip()


def is_quota_or_rate_error(err: Exception | str) -> bool:
    """Return True if an error indicates token/usage quota exhaustion, billing limit, or HTTP 429/529."""
    return bool(_QUOTA_ERR_RE.search(str(err or "")))


def extract_json(text: str) -> dict:
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b <= a:
        raise ValueError("no JSON object in the model reply")
    obj = json.loads(text[a : b + 1])
    if not isinstance(obj, dict):
        raise ValueError("model reply is not a JSON object")
    return obj


def validate(obj: dict, universe: set[str], held: set[str], max_pct: int) -> tuple[dict, list[str]]:
    """Keep only well-formed decisions; return (clean object, list of rejections)."""
    errors: list[str] = []
    outcome = str(obj.get("outcome") or "OK").upper()
    if outcome not in OUTCOMES:
        outcome = "OK"
    clean = {
        "outcome": outcome,
        "market_view": str(obj.get("market_view") or "")[:400],
        "no_trade_reason": (str(obj["no_trade_reason"])[:400] if obj.get("no_trade_reason") else None),
        "decisions": [],
    }
    raw = obj.get("decisions")
    if not isinstance(raw, list):
        return clean, ["'decisions' is missing or not a list"]
    for i, d in enumerate(raw):
        if not isinstance(d, dict):
            errors.append(f"decision {i}: not an object")
            continue
        sym, act = str(d.get("symbol") or "").upper(), str(d.get("action") or "").upper()
        if act not in ACTIONS:
            errors.append(f"decision {i} ({sym}): unknown action {act!r}")
            continue
        if act in ("BUY", "HOLD") and sym not in universe:
            errors.append(f"decision {i}: {act} {sym} is outside the universe")
            continue
        if act == "SELL" and sym not in held:
            errors.append(f"decision {i}: {act} {sym} but it is not held")
            continue
        if any(x["symbol"] == sym for x in clean["decisions"]):
            errors.append(f"decision {i}: {sym} appears more than once")
            continue
        try:
            raw_size = d.get("target_exposure_pct") if d.get("size_pct") is None else d.get("size_pct")
            size = float(raw_size or 0)
            conv = float(d.get("conviction") or 0)
            days = int(d.get("holding_days") or 0)
            stop = float(d.get("stop_pct") or 0)
            prop_qty = int(d["proposed_qty"]) if d.get("proposed_qty") is not None else None
        except (TypeError, ValueError, OverflowError):
            errors.append(f"decision {i} ({sym}): non-numeric field")
            continue
        if not (math.isfinite(size) and math.isfinite(conv) and math.isfinite(stop)):
            errors.append(f"decision {i} ({sym}): non-numeric field")
            continue
        if act == "BUY":
            # Fail closed: a BUY must state a positive size, stop and holding period (missing / None / 0 / negative are refused).
            missing = [
                name
                for name, raw_v, v in (
                    ("size_pct", raw_size, size),
                    ("holding_days", d.get("holding_days"), days),
                    ("stop_pct", d.get("stop_pct"), stop),
                )
                if raw_v is None or isinstance(raw_v, bool) or v <= 0
            ]
            if missing:
                errors.append(f"decision {i} ({sym}): BUY needs a positive {', '.join(missing)} (missing, zero or negative)")
                continue
        # (field, value, low, high); a missing upper bound is shown as inf.
        checks = [
            ("size_pct", size, 0, max_pct),
            ("conviction", conv, 0, 1),
            ("holding_days", days, 0, float("inf")),
            ("stop_pct", stop, 0, 100),
        ]
        bad = [c for c in checks if not (c[2] <= c[1] <= c[3])]
        if prop_qty is not None and prop_qty < 0:
            errors.append(f"decision {i} ({sym}): proposed_qty {prop_qty} is out of range 0-inf")
            continue
        if act == "SELL":
            # The desk sells proposed_qty or all held shares; size/stop/days are unused for a SELL, so an
            # out-of-range value must not throw the exit away. Zero them (conviction: clamp) and leave a note.
            for field, value, lo, hi in bad:
                errors.append(f"note: decision {i} ({sym}): {field} {value} is out of range {lo}-{hi}; SELL kept")
                if field == "conviction":
                    conv = min(max(conv, 0.0), 1.0)
                elif field == "size_pct":
                    size = 0.0
                elif field == "holding_days":
                    days = 0
                else:
                    stop = 0.0
        elif bad:
            field, value, lo, hi = bad[0]
            errors.append(f"decision {i} ({sym}): {field} {value} is out of range {lo}-{hi}")
            continue
        if act == "BUY":
            total = sum(x["size_pct"] for x in clean["decisions"] if x["action"] == "BUY")
            if total + size > MAX_TOTAL_BUY_PCT:
                errors.append(f"decision {i} ({sym}): total BUY size would exceed {MAX_TOTAL_BUY_PCT}% of the account")
                continue
        item = {
            "symbol": sym,
            "action": act,
            "size_pct": size,
            "holding_days": days,
            "stop_pct": stop,
            "conviction": conv,
            "evidence": [str(x)[:60] for x in (d.get("evidence") or [])][:12],
            "rationale": str(d.get("rationale") or "")[:300],
            "playbook": pb if (pb := str(d.get("playbook") or "").strip().upper()) in PLAYBOOKS else "NONE",
        }
        if prop_qty is not None:
            item["proposed_qty"] = prop_qty
        if act == "HOLD":
            # plan update request (prompt v3.8, event_desk/plan_update.py): carried through RAW (no coercion, no range
            # check, never a reason to drop or alter the HOLD) but bounded: only a small JSON scalar is kept, anything else
            # becomes "<invalid>" (_plan_field_raw); plan_update.evaluate's per-field rules decide. On a BUY / SELL the two
            # fields are dropped silently.
            for key in PLAN_FIELDS:
                if key in d:
                    item[key] = _plan_field_raw(d[key])
        clean["decisions"].append(item)
    return clean, errors


# A JSON string value (the (?!\s*:) skips object keys such as "news_id"), no spaces, 3-64 chars.
_ID_VALUE = re.compile(r'(?:[:\[,]\s*)"([^"\s]{3,64})"(?!\s*:)')
_NUMERIC_OR_TIME = re.compile(r"^[\d.,:+\-TZ%$]+$")
_TIMEFRAME = re.compile(r"^\d+[a-zA-Z]{1,3}$")
_EVIDENCE_SPLIT = re.compile(r"[\s,;()=|:/#`]+")
_ENUM_WORDS = frozenset(
    {
        "BULL", "BEAR", "NEUTRAL", "CHOPPY", "NORMAL", "ELEVATED", "CALM", "HIGH", "LOW", "MEDIUM",
        "BUY", "SELL", "HOLD", "LONG", "SHORT", "TRUE", "FALSE", "NONE", "NULL", "PRE", "POST", "RTH",
        "NEWS", "KLINE_ALERT", "MTF_SETUP", "KLINE_WATCH", "REVALIDATE_RTH", "POSITION_EXIT", "SCHEDULED_REVIEW", "PAPER_SUBMIT",
        "BULLISH", "BEARISH", "MIXED", "UNKNOWN", "UNAVAILABLE", "INSUFFICIENT_DATA", "STALE_DATA", "CONNECTED",
        "CLOSED", "PRE_MARKET", "AFTER_HOURS", "WIDE_SPREAD", "THIN_TOUCH", "LARGE_VS_ADV", "NO_ADV", "NO_LIVE_QUOTE",
        "APPROVE", "REDUCE", "VETO", "SINGLE_EXPIRY", "HORIZON_BEYOND_LAST_EXPIRY", "HORIZON_SHORTER_THAN_FRONT_EXPIRY",
        "IBKR_PAPER", "ALPACA_IEX", "MASSIVE_DAILY_CACHE", "YFINANCE_INTRADAY", "YFINANCE_MACRO",
        "DISCONNECTED", "SUBMITTED", "FILLED", "CANCELLED", "PENDING", "FAILED", "TIMEOUT", "DELAYED", "REALTIME", "FROZEN", "HISTORICAL",
    }
)


def known_ids(data_texts: list[str], universe: set[str]) -> set[str]:
    """Id-shaped JSON string values in the run's data (news ids, event ids, alert/setup codes such as INSIDE_BAR, NR7,
    HAMMER): no spaces, 3-64 chars, and an underscore, or letters and digits (6+ chars, or upper case), or an upper-case
    word of 6+ letters. Object keys, universe symbols, plain tickers (<= 5 letters), numbers, times, timeframes and
    status words are excluded. A heuristic hallucination filter, not a security boundary: risk checks still apply."""
    out: set[str] = set()
    for txt in data_texts:
        for v in _ID_VALUE.findall(txt or ""):
            if v.upper() in universe or v.upper() in _ENUM_WORDS or _NUMERIC_OR_TIME.match(v) or _TIMEFRAME.match(v):
                continue
            alnum = any(c.isdigit() for c in v) and any(c.isalpha() for c in v)
            if "_" in v or (alnum and (len(v) >= 6 or v.isupper())) or (v.isalpha() and v.isupper() and len(v) >= 6):
                out.add(v)
    return out


def ground_buy_evidence(
    clean: dict, *, data_texts: list[str], called_tools: set[str], universe: set[str], raw_final: dict | None = None
) -> tuple[dict, list[str]]:
    """Grounding gate: a BUY must cite >= 1 id found in this run's data (news_id, alert/setup code, ...) or a tool it
    called successfully.

    Otherwise the BUY becomes a HOLD (size 0) before risk checks. SELL / HOLD are never blocked: holding back an exit
    would keep risk on. `data_texts` must hold only data given to the model, never the model's own replies.
    `raw_final` is the model's unvalidated final object: `validate` cuts evidence to 60 chars for display, so the gate
    reads the full evidence from there (first decision per symbol, as `validate` keeps).
    """
    ids = known_ids(data_texts, {str(u).upper() for u in universe})
    tools = {str(t) for t in called_tools}
    raw_ev: dict[str, list] = {}
    raw_decs = raw_final.get("decisions") if isinstance(raw_final, dict) else None
    for rd in raw_decs if isinstance(raw_decs, list) else []:
        if isinstance(rd, dict) and isinstance(rd.get("evidence"), list):
            raw_ev.setdefault(str(rd.get("symbol") or "").upper(), rd["evidence"])
    errors: list[str] = []
    out = {**clean, "decisions": []}
    for d in clean.get("decisions") or []:
        if d.get("action") != "BUY":
            out["decisions"].append(d)
            continue
        tokens: set[str] = set()
        for ev in (raw_ev.get(str(d.get("symbol") or "").upper()) or d.get("evidence") or [])[:12]:
            s = str(ev).strip()[:500]
            tokens.add(s)
            tokens.update(t.strip(".:'\"[]{}") for t in _EVIDENCE_SPLIT.split(s) if t)
        if tokens & ids or tokens & tools:
            out["decisions"].append(d)
            continue
        reason = "ungrounded BUY blocked: evidence cites no news_id / alert code / called tool from this run's data"
        out["decisions"].append({**d, "action": "HOLD", "size_pct": 0.0, "blocked_reason": reason})
        errors.append(f"{d.get('symbol')}: BUY evidence {list(d.get('evidence') or [])[:3]} not found in this run's data; converted to HOLD")
    return out, errors


def call_claude_cli(system: str, user: str, model: str, timeout: int) -> dict:
    """One headless call with every tool disabled and no MCP servers loaded, run from an empty temp folder."""
    exe = shutil.which("claude")
    if not exe:
        raise RuntimeError("the `claude` command is not on PATH")
    cmd = [exe, "-p", "--output-format", "json", "--no-session-persistence", "--system-prompt", system]
    if model:
        cmd += ["--model", model]
    # --tools "" only covers built-in tools; --strict-mcp-config with no --mcp-config also keeps every user/project MCP
    # server out, so text inside news (untrusted) cannot reach Poe, market-data or any other connector.
    # --setting-sources "" keeps the user's own Claude Code setup out: without it every call also carried the personal
    # CLAUDE.md and plugin hook text (about 5,400 tokens) and could consult a second model (advisorModel). The login is not
    # a setting and still works.
    cmd += ["--tools", "", "--strict-mcp-config", "--setting-sources", ""]
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT") and not (_SECRET_ENV.search(k) and not k.startswith("ANTHROPIC_"))
    }
    with tempfile.TemporaryDirectory(prefix="desk_llm_", ignore_cleanup_errors=True) as tmp:
        r = subprocess.run(cmd, input=user, capture_output=True, text=True, encoding="utf-8", timeout=timeout, cwd=tmp, env=env)
    if r.returncode != 0:
        # the CLI writes notices (e.g. "Advisor disabled ...") to stderr even when the real error is the JSON
        # `result` on stdout, so that result is read first; stderr / raw stdout only when there is none
        result_text = _cli_json_result(r.stdout)
        if result_text:
            raise llm_health.cli_error(f"claude exited {r.returncode}: {result_text[:300]}", "result")
        raise llm_health.cli_error(f"claude exited {r.returncode}: {(r.stderr or r.stdout)[:300]}", "stderr" if r.stderr else "stdout")
    outer = json.loads(r.stdout)
    if outer.get("is_error"):
        raise llm_health.cli_error(f"claude reported an error: {str(outer.get('result'))[:300]}", "result")
    return {"text": str(outer.get("result") or ""), "models": sorted((outer.get("modelUsage") or {}).keys())}


def _cli_json_result(stdout: str | None) -> str:
    """The `result` text of the CLI's --output-format json error reply (is_error true), else "".

    A result without is_error may be the model's own words, so it never becomes an error text (llm_health reads the
    "result" stream for AUTH / quota wording)."""
    try:
        outer = json.loads(stdout or "")
    except (ValueError, TypeError):
        return ""
    if not isinstance(outer, dict) or outer.get("is_error") is not True:
        return ""
    return str(outer.get("result") or "").strip()


def _env_key(names: tuple[str, ...]) -> str:
    for n in names:
        v = os.environ.get(n, "").strip()
        if v:
            return v
    return ""


def _scrub(text: str, secret: str) -> str:
    return text.replace(secret, "<redacted>") if secret else text


def _post_json(url: str, headers: dict[str, str], payload: dict, timeout: int, secret: str, opener=None) -> dict:
    raw_req = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=raw_req, headers=headers, method="POST")
    open_fn = opener or urllib.request.urlopen
    try:
        with open_fn(req, timeout=timeout) as r:
            raw = r.read(MAX_HTTP_BYTES)
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read(1000).decode("utf-8", errors="replace")
        except Exception:
            pass
        raise llm_health.http_error(_scrub(f"HTTP {exc.code}: {body[:250]}", secret), exc.code) from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise llm_health.transport_error(_scrub(f"{type(exc).__name__}: {exc}", secret), type(exc).__name__) from None
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError:
        raise llm_health.bad_reply_error("LLM API reply is not valid JSON") from None


def call_anthropic_api(
    system: str,
    user: str,
    model: str = DEFAULT_ANTHROPIC_MODEL,
    timeout: int = 120,
    *,
    api_key: str | None = None,
    opener=None,
) -> dict:
    """Call Anthropic Messages API directly via HTTPS (no external SDK required)."""
    key = (api_key or _env_key(ANTHROPIC_KEY_ENVS)).strip()
    if not key:
        raise RuntimeError("ANTHROPIC_API_KEY / DESK_ANTHROPIC_API_KEY is not set")
    mdl = (model or DEFAULT_ANTHROPIC_MODEL).strip()
    headers = {
        "x-api-key": key,
        "anthropic-version": ANTHROPIC_VERSION,
        "content-type": "application/json",
    }
    payload = {
        "model": mdl,
        "max_tokens": 1200,
        "temperature": 0,
        "system": system,
        "messages": [{"role": "user", "content": user}],
    }
    resp = _post_json(ANTHROPIC_URL, headers, payload, timeout, key, opener=opener)
    blocks = resp.get("content") or []
    texts = [str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"]
    return {"text": "\n".join(texts).strip(), "models": [str(resp.get("model") or mdl)]}


def _call_openai_compat(
    *,
    url: str,
    api_key: str,
    missing_key_msg: str,
    model: str,
    default_model: str,
    system: str,
    user: str,
    timeout: int = 120,
    opener=None,
) -> dict:
    """Call an OpenAI-compatible Chat Completions endpoint over HTTPS."""
    key = (api_key or "").strip()
    if not key:
        raise RuntimeError(missing_key_msg)
    mdl = (model or default_model).strip()
    headers = {
        "Authorization": f"Bearer {key}",
        "content-type": "application/json",
    }
    payload = {
        "model": mdl,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    resp = _post_json(url, headers, payload, timeout, key, opener=opener)
    choices = resp.get("choices") or []
    msg = (choices[0].get("message") or {}) if choices else {}
    return {"text": _strip_think_tags(str(msg.get("content") or "")), "models": [str(resp.get("model") or mdl)]}


def call_poe_api(
    system: str,
    user: str,
    model: str = DEFAULT_POE_MODEL,
    timeout: int = 120,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    opener=None,
) -> dict:
    """Call Poe OpenAI-compatible Chat Completions API via HTTPS."""
    return _call_openai_compat(
        url=(base_url or POE_URL).strip(),
        api_key=api_key or _env_key(POE_KEY_ENVS),
        missing_key_msg="POE_API_KEY / DESK_POE_API_KEY is not set",
        model=model,
        default_model=DEFAULT_POE_MODEL,
        system=system,
        user=user,
        timeout=timeout,
        opener=opener,
    )


def call_deepseek_api(
    system: str,
    user: str,
    model: str = DEFAULT_DEEPSEEK_MODEL,
    timeout: int = 120,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    opener=None,
) -> dict:
    """Call DeepSeek OpenAI-compatible Chat Completions API via HTTPS."""
    return _call_openai_compat(
        url=(base_url or DEEPSEEK_URL).strip(),
        api_key=api_key or _env_key(DEEPSEEK_KEY_ENVS),
        missing_key_msg="DEEPSEEK_API_KEY / DESK_DEEPSEEK_API_KEY is not set",
        model=model,
        default_model=DEFAULT_DEEPSEEK_MODEL,
        system=system,
        user=user,
        timeout=timeout,
        opener=opener,
    )


def call_qwen_api(
    system: str,
    user: str,
    model: str = DEFAULT_QWEN_MODEL,
    timeout: int = 120,
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    opener=None,
) -> dict:
    """Call Qwen (Alibaba DashScope) OpenAI-compatible Chat Completions API via HTTPS."""
    return _call_openai_compat(
        url=(base_url or QWEN_URL).strip(),
        api_key=api_key or _env_key(QWEN_KEY_ENVS),
        missing_key_msg="QWEN_API_KEY / DASHSCOPE_API_KEY / DESK_QWEN_API_KEY is not set",
        model=model,
        default_model=DEFAULT_QWEN_MODEL,
        system=system,
        user=user,
        timeout=timeout,
        opener=opener,
    )


TIME_EXIT_REASONS = ("EOD_EXIT", "TIME_STOP")


def exit_reason_of(event: dict | None) -> str:
    """The event's OWN payload.reason_code (upper case) for model routing; "" when absent. reason_codes is not read."""
    payload = (event or {}).get("payload") if isinstance(event, dict) else None
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("reason_code") or "").strip().upper()


def select_model(
    cfg: dict | None = None,
    *,
    trigger_type: str = "",
    market_session: str = "",
    trigger_source: str = "",
    exit_reason: str = "",
) -> str:
    """Route routine media news to fast_model (Haiku) and MTF/K-line/exits/official macro to Sonnet.

    A POSITION_EXIT whose own reason_code (`exit_reason`) is EOD_EXIT or TIME_STOP uses time_exit_model (claude_cli) or
    anthropic_time_exit_model (anthropic_api) when that key is non-empty; other providers and every other trigger are
    unchanged. A non-empty [llm] model still wins over everything."""
    lcfg = (cfg or {}).get("llm", {})
    explicit = str(lcfg.get("model") or "").strip()
    if explicit:
        return explicit
    info = active_provider_info(cfg)
    eff = info["effective_provider"]
    trig = str(trigger_type or "").upper()
    sess = str(market_session or "").upper()
    src = str(trigger_source or "").strip().lower()
    high_impact = {
        str(s).strip().lower()
        for s in (lcfg.get("high_impact_sources") or ["fed_press", "bls_news", "sec_press", "sec_edgar_8k", "fda_press", "eia_today"])
    }
    is_high_impact_news = trig in ("NEWS", "REVALIDATE_RTH") and src in high_impact
    is_fast_task = trig in ("NEWS", "REVALIDATE_RTH") and not is_high_impact_news
    is_intraday = trig in ("MTF_SETUP", "KLINE_WATCH") or is_high_impact_news or (trig in ("NEWS", "REVALIDATE_RTH") and sess == "RTH")
    is_time_exit = trig == "POSITION_EXIT" and str(exit_reason or "").strip().upper() in TIME_EXIT_REASONS

    if eff == "anthropic_api":
        if is_time_exit and str(lcfg.get("anthropic_time_exit_model") or "").strip():
            return str(lcfg["anthropic_time_exit_model"]).strip()
        if is_fast_task and str(lcfg.get("anthropic_fast_model") or "").strip():
            return str(lcfg["anthropic_fast_model"]).strip()
        key = "anthropic_intraday_model" if is_intraday else "anthropic_postclose_model"
        return str(lcfg.get(key) or lcfg.get("anthropic_model") or DEFAULT_ANTHROPIC_MODEL)
    if eff == "poe_api":
        if is_fast_task and str(lcfg.get("poe_fast_model") or "").strip():
            return str(lcfg["poe_fast_model"]).strip()
        key = "poe_intraday_model" if is_intraday else "poe_postclose_model"
        return str(lcfg.get(key) or lcfg.get("poe_model") or DEFAULT_POE_MODEL)
    if eff == "deepseek_api":
        if is_fast_task and str(lcfg.get("deepseek_fast_model") or "").strip():
            return str(lcfg["deepseek_fast_model"]).strip()
        return str(lcfg.get("deepseek_model") or DEFAULT_DEEPSEEK_MODEL)
    if eff == "qwen_api":
        if is_fast_task and str(lcfg.get("qwen_fast_model") or "").strip():
            return str(lcfg["qwen_fast_model"]).strip()
        return str(lcfg.get("qwen_model") or DEFAULT_QWEN_MODEL)
    if eff == "claude_cli" and is_time_exit and str(lcfg.get("time_exit_model") or "").strip():
        return str(lcfg["time_exit_model"]).strip()
    if is_fast_task and str(lcfg.get("fast_model") or "").strip():
        return str(lcfg["fast_model"]).strip()
    key = "intraday_model" if is_intraday else "postclose_model"
    return str(lcfg.get(key) or "")


def _provider_available(name: str) -> bool:
    if name == "anthropic_api":
        return bool(_env_key(ANTHROPIC_KEY_ENVS))
    if name == "poe_api":
        return bool(_env_key(POE_KEY_ENVS))
    if name == "deepseek_api":
        return bool(_env_key(DEEPSEEK_KEY_ENVS))
    if name == "qwen_api":
        return bool(_env_key(QWEN_KEY_ENVS))
    if name == "claude_cli":
        return bool(shutil.which("claude"))
    return False


def active_provider_info(cfg: dict | None = None) -> dict:
    """Resolve effective LLM provider and configured fallback chain without exposing API keys."""
    lcfg = (cfg or {}).get("llm", {})
    pref = str(lcfg.get("provider") or "api").strip().lower()
    has_anthropic = bool(_env_key(ANTHROPIC_KEY_ENVS))
    has_poe = bool(_env_key(POE_KEY_ENVS))
    has_deepseek = bool(_env_key(DEEPSEEK_KEY_ENVS))
    has_qwen = bool(_env_key(QWEN_KEY_ENVS))
    has_cli = bool(shutil.which("claude"))

    if pref == "api":
        if has_anthropic:
            eff = "anthropic_api"
        elif has_poe:
            eff = "poe_api"
        elif has_deepseek:
            eff = "deepseek_api"
        elif has_qwen:
            eff = "qwen_api"
        else:
            eff = "unconfigured"
    elif pref == "auto":
        if has_anthropic:
            eff = "anthropic_api"
        elif has_poe:
            eff = "poe_api"
        elif has_deepseek:
            eff = "deepseek_api"
        elif has_qwen:
            eff = "qwen_api"
        else:
            eff = "claude_cli"
    else:
        eff = pref

    if eff == "anthropic_api":
        mdl = str(lcfg.get("model") or lcfg.get("anthropic_model") or DEFAULT_ANTHROPIC_MODEL)
        intra_m = str(lcfg.get("model") or lcfg.get("anthropic_intraday_model") or mdl)
        post_m = str(lcfg.get("model") or lcfg.get("anthropic_postclose_model") or mdl)
        fast_m = str(lcfg.get("model") or lcfg.get("anthropic_fast_model") or intra_m)
        configured = has_anthropic
    elif eff == "poe_api":
        mdl = str(lcfg.get("model") or lcfg.get("poe_model") or DEFAULT_POE_MODEL)
        intra_m = str(lcfg.get("model") or lcfg.get("poe_intraday_model") or mdl)
        post_m = str(lcfg.get("model") or lcfg.get("poe_postclose_model") or mdl)
        fast_m = str(lcfg.get("model") or lcfg.get("poe_fast_model") or intra_m)
        configured = has_poe
    elif eff == "deepseek_api":
        mdl = str(lcfg.get("model") or lcfg.get("deepseek_model") or DEFAULT_DEEPSEEK_MODEL)
        intra_m = mdl
        post_m = mdl
        fast_m = str(lcfg.get("model") or lcfg.get("deepseek_fast_model") or mdl)
        configured = has_deepseek
    elif eff == "qwen_api":
        mdl = str(lcfg.get("model") or lcfg.get("qwen_model") or DEFAULT_QWEN_MODEL)
        intra_m = mdl
        post_m = mdl
        fast_m = str(lcfg.get("model") or lcfg.get("qwen_fast_model") or mdl)
        configured = has_qwen
    elif eff == "unconfigured":
        mdl = f"{DEFAULT_ANTHROPIC_MODEL} | {DEFAULT_POE_MODEL} | {DEFAULT_DEEPSEEK_MODEL} | {DEFAULT_QWEN_MODEL}"
        fast_m, intra_m, post_m = mdl, mdl, mdl
        configured = False
    else:
        mdl = str(lcfg.get("model") or "claude-cli-default")
        intra_m = str(lcfg.get("model") or lcfg.get("intraday_model") or mdl)
        post_m = str(lcfg.get("model") or lcfg.get("postclose_model") or mdl)
        fast_m = str(lcfg.get("model") or lcfg.get("fast_model") or intra_m)
        configured = has_cli

    raw_fbs = lcfg.get("fallback_providers")
    fb_list = list(DEFAULT_FALLBACK_PROVIDERS) if raw_fbs is None else [str(x).strip().lower() for x in raw_fbs]
    configured_fallbacks: list[str] = []
    for p in fb_list:
        if p and p != eff and p not in configured_fallbacks and _provider_available(p):
            configured_fallbacks.append(p)

    return {
        "configured_mode": pref,
        "effective_provider": eff,
        "model": mdl,
        "routing": {"fast_model": fast_m, "intraday_model": intra_m, "postclose_model": post_m},
        "key_or_cli_present": configured,
        "available_keys": {
            "anthropic_api": has_anthropic,
            "poe_api": has_poe,
            "deepseek_api": has_deepseek,
            "qwen_api": has_qwen,
            "claude_cli": has_cli,
        },
        "configured_fallbacks": configured_fallbacks,
    }


def _build_single_caller(provider: str, cfg: dict, timeout: int, *, model_override: str = ""):
    lcfg = (cfg or {}).get("llm", {})
    override = model_override.strip()
    if provider == "anthropic_api":
        mdl = override or str(lcfg.get("model") or lcfg.get("anthropic_model") or DEFAULT_ANTHROPIC_MODEL)
        return lambda s, u: call_anthropic_api(s, u, mdl, timeout)
    if provider == "poe_api":
        mdl = override or str(lcfg.get("model") or lcfg.get("poe_model") or DEFAULT_POE_MODEL)
        url = str(lcfg.get("poe_base_url") or POE_URL)
        return lambda s, u: call_poe_api(s, u, mdl, timeout, base_url=url)
    if provider == "deepseek_api":
        mdl = override or str(lcfg.get("deepseek_model") or DEFAULT_DEEPSEEK_MODEL)
        url = str(lcfg.get("deepseek_base_url") or DEEPSEEK_URL)
        return lambda s, u: call_deepseek_api(s, u, mdl, timeout, base_url=url)
    if provider == "qwen_api":
        mdl = override or str(lcfg.get("qwen_model") or DEFAULT_QWEN_MODEL)
        url = str(lcfg.get("qwen_base_url") or QWEN_URL)
        return lambda s, u: call_qwen_api(s, u, mdl, timeout, base_url=url)
    if provider == "claude_cli":
        mdl = override or str(lcfg.get("model") or "")
        return lambda s, u: call_claude_cli(s, u, mdl, timeout)
    raise ValueError(f"unknown llm.provider {provider!r}")


def _with_model_retry(first_fn, second_fn, provider: str, first_model: str, second_model: str):
    """Call `first_fn`; on ANY exception call `second_fn` (same provider, another model) once. Its error is the result."""

    def call(system: str, user: str) -> dict:
        try:
            return first_fn(system, user)
        except Exception as exc:  # noqa: BLE001 - every failure of the time-exit model gets the one retry
            logger.warning(
                "LLM provider %s model %s failed (%s); retrying once with model %s", provider, first_model, error_text_for_log(exc), second_model
            )
        return second_fn(system, user)

    return call


def make_caller(
    cfg: dict, *, model_override: str | None = None, clock=time.monotonic, retry_model: str | None = None, failover_classes=None
):
    """Build the stateless `(system, user) -> dict` caller with automatic quota/rate-limit fallbacks.

    `retry_model` (time exits only): when it is non-empty and differs from `model_override`, a failure of the primary
    call (any exception) is retried ONCE on the same provider with `retry_model` before anything else, without a
    cooldown; only the retry's own error goes on to the cooldown / fallback chain or propagates. Otherwise unchanged.

    `failover_classes=None` (or `{QUOTA}`) keeps the `main` behaviour (the risk reviewer relies on it). A wider set,
    e.g. `llm_health.RESEARCH_FAILOVER`, routes through `llm_health.run_chain` (node health, budget, LLMUnavailable);
    the same-provider `retry_model` retry still runs first, inside the primary node of that chain."""
    info = active_provider_info(cfg)
    lcfg = (cfg or {}).get("llm", {})
    timeout = int(lcfg.get("timeout_seconds", 120))
    eff = info["effective_provider"]
    override = (model_override or "").strip()
    if eff == "unconfigured":
        raise RuntimeError(
            "No LLM API key configured (claude_cli disabled). "
            "Set ANTHROPIC_API_KEY, POE_API_KEY, DEEPSEEK_API_KEY, or QWEN_API_KEY in environment or data/desk/.env."
        )

    primary_fn = _build_single_caller(eff, cfg, timeout, model_override=override)
    retry = (retry_model or "").strip()
    use_retry = bool(retry and retry != override and not str(lcfg.get("model") or "").strip())
    if use_retry:
        retry_fn = _build_single_caller(eff, cfg, timeout, model_override=retry)
        primary_fn = _with_model_retry(primary_fn, retry_fn, eff, override or "default", retry)
    fallbacks = list(info.get("configured_fallbacks") or [])
    fc = None if failover_classes is None else llm_health.validate_failover_classes(failover_classes)
    if fc is not None and fc != llm_health.MAIN_FAILOVER:
        return _make_chain_caller(cfg, eff, fallbacks, override, fc, clock, retry=retry if use_retry else "")
    if not fallbacks:
        return primary_fn

    cooldown_s = max(0.0, float(lcfg.get("fallback_cooldown_seconds", 300)))
    chain: list[tuple[str, object]] = [(eff, primary_fn)]
    for fb_name in fallbacks:
        chain.append((fb_name, _build_single_caller(fb_name, cfg, timeout, model_override="")))

    def resilient_caller(system: str, user: str) -> dict:
        now = clock()
        active: list[tuple[str, object]] = []
        skipped: list[tuple[str, object]] = []
        with _COOLDOWN_LOCK:
            for pname, fn in chain:
                until = _COOLDOWN_UNTIL.get(pname, 0.0)
                if now < until:
                    skipped.append((pname, fn))
                else:
                    active.append((pname, fn))
        ordered = active + skipped
        last_exc: Exception | None = None
        for idx, (pname, fn) in enumerate(ordered):
            try:
                res = fn(system, user)
                with _COOLDOWN_LOCK:
                    _COOLDOWN_UNTIL.pop(pname, None)
                return res
            except Exception as exc:
                last_exc = exc
                if not is_quota_or_rate_error(exc) or idx == len(ordered) - 1:
                    raise
                if cooldown_s > 0:
                    with _COOLDOWN_LOCK:
                        _COOLDOWN_UNTIL[pname] = clock() + cooldown_s
                logger.warning("LLM provider %s hit token/rate limit (%s); falling back", pname, exc)
        assert last_exc is not None
        raise last_exc

    return resilient_caller


def _make_chain_caller(cfg: dict, eff: str, fallbacks: list[str], override: str, failover_classes: frozenset, clock, *, retry: str = ""):
    """Research-mode caller: each node is rebuilt per attempt with the budget-clipped timeout (see llm_health)."""
    ccfg = llm_health.load_config((cfg or {}).get("llm", {}))

    def node(name: str, mdl: str) -> llm_health.ChainNode:
        return llm_health.ChainNode(name, mdl, lambda t: _build_single_caller(name, cfg, t, model_override=mdl), available=_provider_available(name))

    def primary_build(t):
        # the time-exit model's one same-provider retry runs first; only the retry's own error reaches the chain.
        # The retry gets only what is left of this node's allotment `t` (measured on the chain clock), so the node
        # never takes longer than `t`; with less than `min_attempt_s` left the first error goes to the chain.
        first = _build_single_caller(eff, cfg, t, model_override=override)
        if not retry:
            return first

        def call(system: str, user: str) -> dict:
            start = clock()
            try:
                return first(system, user)
            except Exception as exc:  # noqa: BLE001 - every failure of the time-exit model may get the one retry
                left = t - (clock() - start)
                if left < ccfg.min_attempt_s:
                    logger.warning("LLM provider %s model %s failed (%s); no retry: %.0fs of the node's time left", eff, override or "default",
                                   error_text_for_log(exc), left)  # fmt: skip
                    raise
                logger.warning(
                    "LLM provider %s model %s failed (%s); retrying once with model %s", eff, override or "default", error_text_for_log(exc), retry
                )
            return _build_single_caller(eff, cfg, max(1, int(left)), model_override=retry)(system, user)

        return call

    primary = llm_health.ChainNode(eff, override, primary_build, available=_provider_available(eff))
    nodes = [primary] + [node(fb, "") for fb in fallbacks]

    def chain_caller(system: str, user: str) -> dict:
        return llm_health.run_chain(
            nodes,
            system,
            user,
            cfg=ccfg,
            failover_classes=failover_classes,
            clock=clock,
            quota_until=_COOLDOWN_UNTIL,
            quota_lock=_COOLDOWN_LOCK,
            quota_pred=is_quota_or_rate_error,
        )

    return chain_caller
