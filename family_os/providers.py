from __future__ import annotations

import json
import base64
import os
import shutil
import socket
import subprocess
import tempfile
from dataclasses import dataclass, field
from typing import Any, Protocol, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


PINNED_MODEL = "qwen3.8:27b"


class ProviderError(RuntimeError):
    pass


class StructuredChatProvider(Protocol):
    name: str
    model: str

    def complete(self, *, system: str, user: str, schema: dict[str, Any], thinking: bool | str = False) -> dict[str, Any]: ...


@dataclass
class LocalChatProvider:
    """Small HTTP adapter for Ollama or an OpenAI-compatible local server (for LM Studio)."""

    kind: str = "ollama"
    model: str = PINNED_MODEL
    base_url: str = "http://127.0.0.1:11434"
    timeout: float = 90.0
    last_metrics: dict[str, Any] = field(default_factory=dict, init=False)
    preflight: Callable[[], None] | None = field(default=None, repr=False)

    @property
    def name(self) -> str:
        return f"{self.kind} / {self.model}"

    def complete(self, *, system: str, user: str, schema: dict[str, Any], thinking: bool | str = False,
                 images: tuple[bytes, ...] = ()) -> dict[str, Any]:
        # Explicit byte inputs only: never fetch remote images or read arbitrary paths.
        # Bound the experimental capture payload before preflight or HTTP activity.
        if not isinstance(images, (tuple, list)) or any(not isinstance(item, bytes) for item in images):
            raise ProviderError("Image input must be a sequence of bytes")
        if len(images) > 4 or sum(len(item) for item in images) > 20 * 1024 * 1024:
            raise ProviderError("Images exceed the four-image / 20 MiB request limit")
        encoded_images = []
        for item in images:
            if not isinstance(item, bytes):
                raise ProviderError("Image input must be bytes")
            if item.startswith(b'\x89PNG\r\n\x1a\n'):
                mime = 'image/png'
            elif item.startswith(b'\xff\xd8\xff'):
                mime = 'image/jpeg'
            else:
                raise ProviderError("Only PNG and JPEG image inputs are supported")
            encoded_images.append((mime, base64.b64encode(item).decode('ascii')))
        user_message: dict[str, Any] = {"role": "user", "content": user}
        if encoded_images:
            if self.kind == "ollama":
                user_message["images"] = [encoded for _, encoded in encoded_images]
            elif self.kind == "lmstudio":
                user_message["content"] = [{"type": "text", "text": user}] + [
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}}
                    for mime, encoded in encoded_images
                ]
        if self.preflight:
            self.preflight()
        if self.kind == "ollama":
            url = f"{self.base_url.rstrip('/')}/api/chat"
            payload = {
                "model": self.model,
                "messages": [{"role": "system", "content": system}, user_message],
                "stream": False,
                "format": schema,
                "options": {"temperature": 0, "num_ctx": 8192},
                "think": thinking,
                "keep_alive": "2m",
            }
        elif self.kind == "lmstudio":
            url = f"{self.base_url.rstrip('/')}/v1/chat/completions"
            payload = {
                "model": self.model,
                "messages": [{"role": "system", "content": system}, user_message],
                "temperature": 0,
                "response_format": {"type": "json_schema", "json_schema": {"name": "family_os", "strict": True, "schema": schema}},
            }
        else:
            raise ProviderError(f"Unsupported local provider: {self.kind}")

        request = Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urlopen(request, timeout=self.timeout) as response:
                result = json.loads(response.read())
        except (HTTPError, URLError, TimeoutError, socket.timeout, json.JSONDecodeError) as exc:
            raise ProviderError(f"{self.kind} request failed: {exc}") from exc

        try:
            if self.kind == "ollama":
                self.last_metrics = {key: result.get(key) for key in ("total_duration", "load_duration", "prompt_eval_count", "prompt_eval_duration", "eval_count", "eval_duration")}
            content = result["message"]["content"] if self.kind == "ollama" else result["choices"][0]["message"]["content"]
            return json.loads(content) if isinstance(content, str) else content
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise ProviderError(f"{self.kind} returned invalid structured output") from exc


def provider_from_environment() -> LocalChatProvider | None:
    kind = os.environ.get("FAMILY_OS_PROVIDER", "ollama").strip().lower()
    if kind in {"", "none", "rules"}:
        return None
    default_url = "http://127.0.0.1:11434" if kind == "ollama" else "http://127.0.0.1:1234"
    return LocalChatProvider(
        kind=kind,
        model=os.environ.get("FAMILY_OS_MODEL", PINNED_MODEL),
        base_url=os.environ.get("FAMILY_OS_MODEL_URL", default_url),
        timeout=float(os.environ.get("FAMILY_OS_MODEL_TIMEOUT", "90")),
    )


CLOUD_MODEL = os.environ.get("FAMILY_OS_CLOUD_MODEL", "claude-sonnet-5-5")


@dataclass
class CloudCliProvider:
    """Text-only cloud model through the Claude Code command line (`claude -p`), billed to the user's Claude plan.

    Pictures are refused here on purpose: in cloud mode they are still read on this computer and only the
    resulting text (item, place) reaches the cloud.
    """

    model: str = CLOUD_MODEL
    timeout: float = 120.0
    kind: str = "claude-cli"
    last_metrics: dict[str, Any] = field(default_factory=dict, init=False)

    @property
    def name(self) -> str:
        return f"cloud / {self.model}"

    def complete(self, *, system: str, user: str, schema: dict[str, Any], thinking: bool | str = False,
                 images: tuple[bytes, ...] = ()) -> dict[str, Any]:
        if images:
            raise ProviderError("Pictures are never sent to the cloud model")
        exe = shutil.which("claude")
        if not exe:
            raise ProviderError("The claude command line is not installed")
        command = [exe, "-p", "--model", self.model, "--output-format", "json", "--json-schema", json.dumps(schema),
                   "--system-prompt", system, "--tools", "", "--setting-sources", "", "--no-session-persistence"]
        # An empty working folder: the cloud model sees only this prompt, never project files.
        with tempfile.TemporaryDirectory(prefix="family-os-cloud-") as empty:
            try:
                done = subprocess.run(command, input=user, capture_output=True, text=True, encoding="utf-8",
                                      timeout=self.timeout, cwd=empty)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise ProviderError(f"cloud request failed: {type(exc).__name__}") from exc
        try:
            result = json.loads(done.stdout)
        except json.JSONDecodeError as exc:
            raise ProviderError(f"cloud request failed (exit {done.returncode})") from exc
        if result.get("is_error") or not isinstance(result.get("structured_output"), dict):
            # Say why (a usage limit, an API error, a refusal), but never echo the prompt.
            reason = result.get("api_error_status") or str(result.get("result") or result.get("subtype") or "")[:160]
            raise ProviderError(f"cloud model returned no structured output: {reason}")
        self.last_metrics = {"duration_ms": result.get("duration_ms"), "cost_usd": result.get("total_cost_usd")}
        return result["structured_output"]
