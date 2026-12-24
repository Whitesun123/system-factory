"""The cloud providers that System Factory can talk to: their fixed addresses, models and list prices.

The list is data (`cloud_catalog.json`), read from each provider's own documentation on the date it names. A key is only
ever sent to the address given here: neither a configuration file nor the page can pair a provider with another one.
Context limits stay below the size from which a provider charges more, so one price holds for every request.

A provider is listed only if its documentation gives a price, an enforced reply schema and an output limit that also
covers hidden reasoning. Without the last one, nobody could say beforehand what a request may cost at most."""
from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any, Literal

Vendor = Literal["anthropic", "openai", "google", "mistral"]
CATALOG = Path(__file__).with_name("cloud_catalog.json")
MICRO = 1_000_000


@dataclass(frozen=True, slots=True)
class CloudModel:
    model_id: str
    context_limit: int
    max_output_tokens: int
    input_microusd: int   # for a million tokens
    output_microusd: int


@dataclass(frozen=True, slots=True)
class CloudVendor:
    id: str
    name: str
    origin: str
    api_prefix: str
    keys_at: str       # where a person gets a key
    price_source: str
    checked_on: str
    models: tuple[CloudModel, ...]


@cache
def vendors() -> dict[str, CloudVendor]:
    content = json.loads(CATALOG.read_text(encoding="utf-8"))
    return {v["id"]: CloudVendor(**{**v, "checked_on": content["checked_on"],
                                    "models": tuple(_model(m) for m in v["models"])}) for v in content["vendors"]}


def _model(row: dict[str, Any]) -> CloudModel:
    return CloudModel(row["model_id"], row["context_limit"], row["max_output_tokens"],
                      int(Decimal(row["input_usd"]) * MICRO), int(Decimal(row["output_usd"]) * MICRO))
