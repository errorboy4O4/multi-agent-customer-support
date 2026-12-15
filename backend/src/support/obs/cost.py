"""Estimated cost per provider and model, from a dated price file (M9 plan, Task 2; D23).

A model is priced only when its logged tokens can be matched to what the provider bills;
otherwise it shows tokens only, with the reason. Calls the provider sent no usage data
for are never priced as zero: they're reported beside the estimate.
"""

import tomllib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from support.obs.metrics import ModelUsage

PRICES_FILE = Path(__file__).with_name("prices.toml")

NO_PRICE = "no published price matched to logged tokens"
NO_USAGE = "no call had usage data"

Key = tuple[str, str]  # (provider, model)


@dataclass(frozen=True)
class Price:
    provider: str
    model: str
    input_usd_per_million: float
    output_usd_per_million: float
    upper_bound: bool  # every unknown can only lower the real figure
    note: str
    source: str
    checked_on: date


@dataclass(frozen=True)
class Unpriced:
    provider: str
    model: str
    reason: str
    source: str
    checked_on: date


@dataclass(frozen=True)
class PriceBook:
    prices: dict[Key, Price]
    unpriced: dict[Key, Unpriced]


@dataclass(frozen=True)
class CostEstimate:
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    no_usage: int
    usd: float | None
    upper_bound: bool
    reason: str | None
    price: Price | None


def load_prices(path: Path = PRICES_FILE) -> PriceBook:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    prices = [Price(**entry) for entry in data.get("price", [])]
    unpriced = [Unpriced(**entry) for entry in data.get("unpriced", [])]
    return PriceBook(
        prices={(p.provider, p.model): p for p in prices},
        unpriced={(u.provider, u.model): u for u in unpriced},
    )


def estimate(usage: ModelUsage, book: PriceBook) -> CostEstimate:
    key = (usage.provider, usage.model)
    price = book.prices.get(key)
    usd: float | None = None
    reason: str | None = None
    if price is None:
        unpriced = book.unpriced.get(key)
        reason = unpriced.reason if unpriced is not None else NO_PRICE
    elif usage.calls == usage.no_usage:
        reason = NO_USAGE
    else:
        usd = (
            usage.input_tokens * price.input_usd_per_million
            + usage.output_tokens * price.output_usd_per_million
        ) / 1_000_000
    return CostEstimate(
        provider=usage.provider,
        model=usage.model,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        no_usage=usage.no_usage,
        usd=usd,
        upper_bound=usd is not None and price is not None and price.upper_bound,
        reason=reason,
        price=price if usd is not None else None,
    )
