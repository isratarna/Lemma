"""USD prices per million tokens, for the usage ledger.

First-party Claude API list prices (checked November 2026). Cache writes use the 5-minute
TTL multiplier (1.25x input). Unknown models cost 0 and log a warning once, so a new model
ID never breaks a call; add it here.
"""

import logging
from dataclasses import dataclass

log = logging.getLogger(__name__)

M = 1_000_000


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    cache_read: float
    cache_write: float
    # Optional long-prompt tier: above this many prompt tokens, use the *_long prices.
    long_threshold: int | None = None
    input_long: float = 0.0
    output_long: float = 0.0


def _p(inp: float, out: float, cache_read: float) -> Price:
    return Price(input=inp, output=out, cache_read=cache_read, cache_write=inp * 1.25)


CLAUDE_PRICES: dict[str, Price] = {
    "claude-opus-5-5": _p(4.00, 20.00, 0.20),
    "claude-opus-5": _p(5.00, 25.00, 0.50),
    "claude-sonnet-5-5": _p(2.00, 10.00, 0.10),
    "claude-sonnet-5": _p(2.00, 10.00, 0.20),
    "claude-haiku-5-5": Price(
        input=0.10,
        output=0.50,
        cache_read=0.01,
        cache_write=0.125,
        long_threshold=100_000,
        input_long=0.50,
        output_long=2.50,
    ),
    "claude-haiku-4-5": _p(1.00, 5.00, 0.10),
}

# Voyage AI embeddings, per million input tokens.
VOYAGE_PRICES: dict[str, float] = {
    "voyage-3.5": 0.06,
    "voyage-3.5-lite": 0.02,
    "voyage-3-large": 0.18,
}

_warned: set[str] = set()


def _warn_once(model: str) -> None:
    if model not in _warned:
        _warned.add(model)
        log.warning("No price for model %r; recording cost 0. Add it to app/ai/pricing.py.", model)


def claude_cost(
    model: str,
    *,
    input_tokens: int,
    output_tokens: int,
    cache_creation_input_tokens: int = 0,
    cache_read_input_tokens: int = 0,
) -> float:
    price = CLAUDE_PRICES.get(model)
    if price is None:
        _warn_once(model)
        return 0.0
    inp, out = price.input, price.output
    prompt_tokens = input_tokens + cache_creation_input_tokens + cache_read_input_tokens
    if price.long_threshold is not None and prompt_tokens > price.long_threshold:
        inp, out = price.input_long, price.output_long
    return (
        input_tokens * inp
        + output_tokens * out
        + cache_creation_input_tokens * price.cache_write
        + cache_read_input_tokens * price.cache_read
    ) / M


def voyage_cost(model: str, tokens: int) -> float:
    price = VOYAGE_PRICES.get(model)
    if price is None:
        _warn_once(model)
        return 0.0
    return tokens * price / M
