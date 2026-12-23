"""Fit one request into its target's context window, and bound its input tokens for the reservation.

The bound counts everything that is rendered: message text, a per-message allowance for the chat template, and the
reply schema (some servers place it in the prompt). A byte-level tokenizer never yields more tokens than UTF-8 bytes,
so one token per byte is the bound unless the operator declares a measured `min_bytes_per_token` for the target.
What must be seen is never dropped: when it cannot fit, the request is refused before anything is reserved or sent."""
from __future__ import annotations

import json
import math
from collections.abc import Sequence

from ..config.schema import Target
from ..providers.ports import Message
from .ports import ContextPlan

TOKENS_PER_MESSAGE = 16  # role markers and separators of common chat templates
TEMPLATE_MARGIN = 256    # fixed template text and the generation prompt


class ContextOverflow(Exception):
    """The mandatory content does not fit the target's context window. Nothing was sent."""


def input_bound(messages: Sequence[Message], schema: dict | None, target: Target) -> int:
    size = sum(len(m.content.encode("utf-8", "replace")) for m in messages)
    if schema is not None:
        size += len(json.dumps(schema).encode("utf-8"))
    return math.ceil(size / target.min_bytes_per_token) + TOKENS_PER_MESSAGE * len(messages) + TEMPLATE_MARGIN


def plan(messages: Sequence[Message], schema: dict | None, target: Target, *,
         required: frozenset[int] | None = None) -> ContextPlan:
    """Keep every message when they fit. Otherwise drop the oldest optional ones, in order, and name them.

    `required` holds the indexes that must stay; None means all of them. Dropping a message in the middle of a
    conversation would break the user/assistant alternation, so callers mark exchanges as pairs."""
    available = target.context_limit - target.max_output_tokens
    keep = list(range(len(messages)))
    omitted: list[str] = []
    optional = [] if required is None else [i for i in keep if i not in required]
    bound = input_bound(messages, schema, target)
    while bound > available:
        if not optional:
            raise ContextOverflow(
                f"the required input needs up to {bound} tokens but {target.label} leaves {available} "
                f"(context {target.context_limit}, output {target.max_output_tokens}); nothing was sent. Raise the "
                "context limit, or declare a measured min_bytes_per_token for this target")
        dropped, optional = optional[:2], optional[2:]
        keep = [i for i in keep if i not in dropped]
        omitted += [f"message {i}" for i in dropped]
        bound = input_bound([messages[i] for i in keep], schema, target)
    return ContextPlan(tuple(messages[i] for i in keep), bound, target.max_output_tokens, tuple(omitted))
