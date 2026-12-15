"""Cost estimates from the dated price file (M9 plan, Task 2; D23).

Owner's ruling (15 Dec 2026): Gemini is priced as an upper bound (cached input isn't
logged and is billed lower); Groq shows tokens only (its docs don't say whether
completion_tokens includes the reasoning tokens it bills).
"""

from datetime import date
from pathlib import Path

import pytest

from support.obs.cost import PRICES_FILE, estimate, load_prices
from support.obs.metrics import ModelUsage, stat

PRICED = """
[[price]]
provider = "gemini"
model = "m-priced"
input_usd_per_million = 0.10
output_usd_per_million = 0.40
upper_bound = true
note = "a note"
source = "https://example.com/pricing"
checked_on = 2026-12-15

[[unpriced]]
provider = "groq"
model = "m-unpriced"
reason = "billing of reasoning tokens isn't documented"
source = "https://example.com/model"
checked_on = 2026-12-15
"""


def usage(
    provider: str = "gemini",
    model: str = "m-priced",
    *,
    calls: int = 3,
    input_tokens: int = 1_000_000,
    output_tokens: int = 500_000,
    no_usage: int = 0,
) -> ModelUsage:
    return ModelUsage(
        provider=provider,
        model=model,
        calls=calls,
        latency=stat(calls, 100.0, 200.0),
        errors={},
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        no_usage=no_usage,
    )


@pytest.fixture
def book(tmp_path: Path):
    path = tmp_path / "prices.toml"
    path.write_text(PRICED, encoding="utf-8")
    return load_prices(path)


def test_estimate_uses_the_models_own_price(book) -> None:
    cost = estimate(usage(), book)
    assert cost.usd == pytest.approx(0.30)
    assert cost.upper_bound is True
    assert cost.price is not None and cost.price.source == "https://example.com/pricing"
    assert (cost.input_tokens, cost.output_tokens) == (1_000_000, 500_000)


def test_model_without_a_price_shows_tokens_only(book) -> None:
    cost = estimate(usage("gemini", "m-other"), book)
    assert cost.usd is None
    assert cost.reason == "no published price matched to logged tokens"
    assert (cost.input_tokens, cost.output_tokens) == (1_000_000, 500_000)


def test_unpriced_model_gives_its_recorded_reason(book) -> None:
    cost = estimate(usage("groq", "m-unpriced"), book)
    assert cost.usd is None
    assert cost.reason == "billing of reasoning tokens isn't documented"


def test_calls_without_usage_are_not_priced(book) -> None:
    partly = estimate(usage(calls=3, no_usage=1), book)
    assert partly.usd == pytest.approx(0.30)  # the two calls with usage data only
    assert partly.no_usage == 1
    none = estimate(usage(calls=2, input_tokens=0, output_tokens=0, no_usage=2), book)
    assert none.usd is None
    assert none.reason == "no call had usage data"


def test_price_file_entries_have_source_and_date() -> None:
    book = load_prices(PRICES_FILE)
    entries = [*book.prices.values(), *book.unpriced.values()]
    assert entries
    for entry in entries:
        assert entry.source.startswith("https://")
        assert isinstance(entry.checked_on, date)
    gemini = book.prices[("gemini", "gemini-3.5-flash-lite")]
    assert gemini.upper_bound is True
    assert ("groq", "openai/gpt-oss-120b") in book.unpriced
    assert ("groq", "openai/gpt-oss-120b") not in book.prices
