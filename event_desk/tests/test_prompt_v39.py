"""Prompt v3.9 (2026-12-20): the exit re-review of fix B, and WIDE_SPREAD after fix C.

An exit re-review event (exits._drive_incident, payload sell_review_retry) keeps the original price exit's reason_code,
so v3.8's price-exit rule ("SELL unless a new reason") would push the AI to SELL a position whose trigger has cleared.
v3.9 tells it to decide that review from the run's data, as for EOD_EXIT. It also says that WIDE_SPREAD (a 50 bps
BUY flag) is not a reason to keep a held position, since the SELL gate allows a wider spread."""

from __future__ import annotations

import inspect

from event_desk import agent, exits, risk


def _prompt() -> str:
    return agent.event_system_prompt(25, 8, "PAPER_SUBMIT", 90)


def test_version_is_v41():
    assert agent.PROMPT_VERSION == "desk-agent-v5.2"  # v5.0 keeps the v3.9 text
    assert "Prompt version: desk-agent-v5.2." in _prompt()


def test_the_re_review_paragraph_names_the_real_payload_flag_and_lifts_the_price_exit_rule():
    p = _prompt()
    assert "EXIT RE-REVIEW (a POSITION_EXIT whose payload.sell_review_retry is true)" in p
    assert 'the price-exit rule "SELL unless a new reason" does not apply' in p
    assert "The earlier SELL is context, not an\n  instruction." in p
    assert "A losing position still near its stop with nothing new behind it is a SELL." in p
    # the flag the prompt names is the one the exit monitor actually sets on a re-review event
    assert '"sell_review_retry": True' in inspect.getsource(exits)


def test_the_ordinary_price_exit_rule_is_unchanged():
    p = _prompt()
    assert "For a price exit (STOP_LOSS, TRAILING_STOP, TAKE_PROFIT) SELL the position unless" in p
    assert "They are a review point, not an order to sell." in p


def test_wide_spread_is_a_buy_flag_and_the_sell_gate_is_wider():
    p = _prompt()
    assert "WIDE_SPREAD is a BUY sizing flag, not a reason to keep a held position" in p
    assert risk.INTRADAY_SELL_MAX_SPREAD_BPS > risk.INTRADAY_MAX_SPREAD_BPS  # the sentence is true of the gate
