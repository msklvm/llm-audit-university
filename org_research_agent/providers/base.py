"""Общий контракт адаптеров провайдеров."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class ProviderError(RuntimeError):
    """Ошибка провайдера, безопасная для показа и сохранения без секретов."""


class UnsupportedModeError(ProviderError):
    """Провайдер не реализует указанный режим исследования."""


@dataclass(frozen=True)
class ProviderCapabilities:
    web_search: bool
    provided_context: bool
    max_input_characters: int | None = None


@dataclass
class ProviderRequest:
    question: str
    model: str
    mode: str
    context: list[dict[str, str]] = field(default_factory=list)
    parameters: dict[str, Any] = field(default_factory=dict)
    instructions: str | None = None


@dataclass
class ProviderResponse:
    provider: str
    model: str
    mode: str
    text: str
    sources: list[dict[str, str]]
    parameters: dict[str, Any]
    raw_response: dict[str, Any]


class ModelProvider(Protocol):
    name: str

    def capabilities(self) -> ProviderCapabilities: ...

    async def generate(self, request: ProviderRequest) -> ProviderResponse: ...
