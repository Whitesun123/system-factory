"""What is known about a model's architecture, field by field, each with its source. Nothing is guessed.

Facts are for display: they never admit a call, choose a model or prove an identity. An operator links a configured
model name to a local model file once (`python -m systemfactory model-facts FILE --model NAME`). That reads the header
of the file, not its weights, and stores a small JSON file without the path. A value that is absent stays absent."""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
from collections import Counter
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

FACTS_DIR = "model-facts"
MAX_FACTS_BYTES = 64 * 1024
MAGIC = b"BASALTMF"
VERSIONS = (2, 3)
HEADER_BYTES = 64 * 1024
MAX_META_BYTES = 256 * 1024 * 1024
HEADER = struct.Struct("<8sIIQBB6s32s")  # magic, version, sections, file bytes, part, extra parts, -, pack id
ENTRY = struct.Struct("<64sQQ32sB15s")   # name, offset, bytes, sha256, part, -
FILE_SOURCE = "model file header"
FIELDS = {"layers": "block_count", "embedding": "embedding_length", "feed_forward": "feed_forward_length",
          "heads": "attention.head_count", "kv_heads": "attention.head_count_kv", "experts": "expert_count",
          "experts_used": "expert_used_count"}


class FactsError(ValueError):
    pass


class ModelFacts(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    model: str = Field(min_length=1, max_length=200)
    provider: str | None = Field(default=None, min_length=1, max_length=80)  # needed when two serve the same name
    identity: str = Field(pattern=r"^[0-9a-f]{64}$")
    name: str | None = Field(default=None, max_length=200)
    architecture: str | None = Field(default=None, max_length=80)
    parameters: str | None = Field(default=None, max_length=40)
    layers: int | None = Field(default=None, ge=1, le=100_000)
    embedding: int | None = Field(default=None, ge=1, le=10_000_000)
    feed_forward: int | None = Field(default=None, ge=1, le=10_000_000)
    heads: int | None = Field(default=None, ge=1, le=100_000)
    kv_heads: int | None = Field(default=None, ge=1, le=100_000)
    experts: int | None = Field(default=None, ge=1, le=1_000_000)
    experts_used: int | None = Field(default=None, ge=1, le=1_000_000)
    quantization: str | None = Field(default=None, max_length=80)

    def sourced(self) -> dict[str, dict[str, Any]]:
        return {k: {"value": v, "source": FILE_SOURCE} for k, v in self.model_dump(exclude={"model", "provider"}).items()
                if v is not None}


def read_basalt(path: Path, model: str, provider: str | None = None) -> ModelFacts:
    """The facts in a `.basalt` header. The metadata section is checked against its recorded digest."""
    try:
        with open(path, "rb") as f:
            head = f.read(HEADER_BYTES)
            sections = _sections(head)
            if "meta" not in sections:
                raise FactsError(f"{path.name} has no metadata in this file; name the first part of a split model")
            offset, size, digest = sections["meta"]
            if size > MAX_META_BYTES:
                raise FactsError(f"the metadata of {path.name} is larger than expected")
            f.seek(offset)
            raw = f.read(size)
    except OSError as e:
        raise FactsError(f"{path.name} cannot be read: {e.strerror or type(e).__name__}") from e
    if hashlib.sha256(raw).digest() != digest:
        raise FactsError(f"the metadata of {path.name} does not match its recorded digest")
    try:
        meta = json.loads(raw)
        return ModelFacts(model=model, provider=provider, identity=_identity(sections), **_described(meta))
    except (ValueError, RecursionError) as e:
        raise FactsError(f"the metadata of {path.name} does not have the expected shape") from e


def _sections(head: bytes) -> dict[str, tuple[int, int, bytes]]:
    if len(head) < HEADER.size or head[:8] != MAGIC:
        raise FactsError("this is not a Basalt model file")
    _, version, count, _, part, _, _, _ = HEADER.unpack_from(head)
    if version not in VERSIONS or HEADER.size + count * ENTRY.size > len(head):
        raise FactsError(f"Basalt model file version {version} is not supported")
    if part != 0:
        raise FactsError("this is a later part of a split model; name the first part")
    out = {}
    for i in range(count):
        name, offset, size, digest, where, _ = ENTRY.unpack_from(head, HEADER.size + i * ENTRY.size)
        label = name.rstrip(b"\0").decode("utf-8", "replace")
        if where != part and label == "meta":
            continue  # stored in another file of a split model
        out[label] = (offset, size, digest)
    return out


def _identity(sections: dict[str, tuple[int, int, bytes]]) -> str:
    """The content of the model, independent of its file name: a digest over the digests of its sections."""
    h = hashlib.sha256()
    for name, (_, size, digest) in sorted(sections.items()):
        h.update(name.encode() + b"\0" + struct.pack("<Q", size) + digest)
    return h.hexdigest()


def _described(meta: Any) -> dict[str, Any]:
    if not isinstance(meta, dict):
        raise FactsError("no metadata object")
    keys = meta.get("gguf_kv")
    keys = keys if isinstance(keys, dict) else {}
    arch = _architecture(meta, keys)
    found = {field: _positive(keys.get(f"{arch}.{key}")) for field, key in FIELDS.items()}
    name = meta.get("name")
    return {**found, "architecture": arch, "name": name if isinstance(name, str) and name else None,
            "quantization": _quantization(meta)}


def _architecture(meta: dict[str, Any], keys: dict[str, Any]) -> str | None:
    """Files differ in where they state it; Basalt's own server reads the second place."""
    return next((a for a in (meta.get("arch"), keys.get("general.architecture")) if isinstance(a, str) and a), None)


def _positive(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _quantization(meta: dict[str, Any]) -> str | None:
    """The tensor format that holds the most bytes. Experts are stored elsewhere without a format name, so a model
    with experts reports none here."""
    tensors = meta.get("tensors")
    if not isinstance(tensors, dict) or _described_experts(meta):
        return None
    sizes: Counter[str] = Counter()
    for t in tensors.values():
        if isinstance(t, dict) and isinstance(t.get("type"), str) and _positive(t.get("bytes")):
            sizes[t["type"]] += t["bytes"]
    return sizes.most_common(1)[0][0] if sizes else None


def _described_experts(meta: dict[str, Any]) -> bool:
    keys = meta.get("gguf_kv")
    return isinstance(keys, dict) and _positive(keys.get(f"{_architecture(meta, keys)}.expert_count")) is not None


def save(facts: ModelFacts, data_dir: Path) -> Path:
    directory = data_dir / FACTS_DIR
    directory.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", facts.model)[:60] + "-" + hashlib.sha256("\0".join(filter(None, (facts.model, facts.provider))).encode()).hexdigest()[:8]
    path = directory / f"{slug}.json"
    draft = path.with_suffix(f".{os.getpid()}.tmp")
    draft.write_text(facts.model_dump_json(indent=2, exclude_none=True), encoding="utf-8")
    os.replace(draft, path)
    return path


def load(data_dir: Path) -> tuple[dict[tuple[str | None, str], ModelFacts], list[str]]:
    """Every stored description, and the names of the files that could not be used."""
    out: dict[tuple[str | None, str], ModelFacts] = {}
    refused: list[str] = []
    for path in sorted((data_dir / FACTS_DIR).glob("*.json")):
        try:
            if path.stat().st_size > MAX_FACTS_BYTES:
                raise ValueError("too large")
            facts = ModelFacts.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, ValidationError):
            refused.append(path.name)
            continue
        out[(facts.provider, facts.model)] = facts
    return out, refused
