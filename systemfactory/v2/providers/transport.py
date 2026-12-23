"""HTTP transport for v2 adapters. One request per call: no retries, no redirects, no environment proxies.

`HttpTransport.post` uses the owned-socket sender of `systemfactory.llm`, so cancellation, deadlines and lease loss
abort a v2 request exactly like a v1 one. Tests inject a synthetic transport with the same two methods."""
from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from ... import llm


MAX_METADATA_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Response:
    status: int
    text: str

    def json(self) -> Any:
        """The decoded body, or None when it is not JSON (callers check the shape they need)."""
        try:
            return json.loads(self.text)
        except (ValueError, RecursionError):
            return None


class Transport(Protocol):
    def get(self, url: str, *, headers: Mapping[str, str], timeout: float) -> Response: ...

    def post(self, url: str, body: dict, *, headers: Mapping[str, str], timeout: float,
             should_stop: Callable[[], None] | None) -> Response: ...


class HttpTransport:
    def get(self, url: str, *, headers: Mapping[str, str], timeout: float) -> Response:
        try:  # trust_env=False: a proxy variable must not reroute a request meant for a local endpoint
            # certificates matter for https only; preparing them takes longer than a whole local status read
            with httpx.Client(trust_env=False, follow_redirects=False, timeout=max(timeout, 0.05),
                              verify=not url.startswith("http://")) as client:
                return _read(client, url, headers, time.monotonic() + timeout)
        except httpx.TimeoutException as e:
            raise llm.InferenceTimeout(f"{url} did not answer within {timeout:.1f}s", sent=False) from e
        except httpx.HTTPError as e:
            raise llm.ProviderUnavailable(f"{url} is not reachable: {type(e).__name__}", sent=False) from e

    def post(self, url: str, body: dict, *, headers: Mapping[str, str], timeout: float,
             should_stop: Callable[[], None] | None) -> Response:
        r = llm._post(url, body, timeout=timeout, should_stop=should_stop, what=url, headers=headers)
        return Response(r.status_code, r.text)


def _read(client: httpx.Client, url: str, headers: Mapping[str, str], deadline: float) -> Response:
    """A metadata reply, bounded in size and in total time: httpx's own timeout restarts with every read."""
    parts: list[bytes] = []
    size = 0
    with client.stream("GET", url, headers={**headers, "Accept-Encoding": "identity"}) as r:
        for chunk in r.iter_raw():  # raw: a compressed body is never expanded
            size += len(chunk)
            if size > MAX_METADATA_BYTES:
                raise llm.ProviderError(f"{url} sent more than {MAX_METADATA_BYTES} bytes of metadata", sent=False)
            if time.monotonic() >= deadline:
                raise llm.InferenceTimeout(f"{url} did not finish its answer in time", sent=False)
            parts.append(chunk)
        return Response(r.status_code, b"".join(parts).decode("utf-8", "replace"))


def check_status(r: Response, *, what: str) -> None:
    """Translate an HTTP refusal. 401, 403, 404 and 429 are answered before any generation, so nothing ran; any other
    failure may have consumed tokens and keeps its reservation."""
    if r.status < 300:
        return
    detail = f"{what} returned HTTP {r.status}: {llm.redact(r.text[:300])}"
    if r.status in (401, 403):
        raise llm.AccessRefused(detail, sent=False)
    if r.status == 404:
        raise llm.ModelNotFound(detail, sent=False)
    if r.status == 429:
        raise llm.RateLimited(detail, sent=False)
    if r.status in (400, 422):
        raise llm.UnsupportedRequest(f"{detail}. The request is not repeated without its constraints.")
    if r.status == 503:
        raise llm.ProviderUnavailable(detail)
    raise llm.ProviderError(detail)
