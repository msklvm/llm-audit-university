"""Адаптер Anthropic Messages API."""

from __future__ import annotations

import os
from typing import Any

import httpx

from org_research_agent.providers.base import (
    ProviderCapabilities,
    ProviderError,
    ProviderRequest,
    ProviderResponse,
    UnsupportedModeError,
)
from org_research_agent.providers.openai import OpenAIProvider


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key: str | None = None, timeout: float = 240.0):
        self.api_key = api_key if api_key is not None else os.getenv("ANTHROPIC_API_KEY", "")
        self.timeout = timeout

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(web_search=True, provided_context=True)

    @staticmethod
    def _content(request: ProviderRequest) -> tuple[str, str | None]:
        if request.mode == "knowledge":
            if request.context:
                raise ProviderError("Режим собственных знаний не принимает предоставленный контекст")
            return request.question, None
        if request.mode == "web_search":
            if request.context:
                raise ProviderError("Режим веб-поиска не принимает заранее собранный контекст")
            return request.question, (
                "Use the web search tool before answering. Base current factual claims on search results, "
                "cite sources, and say when a claim cannot be verified."
            )
        if request.mode == "provided_context":
            if not request.context:
                raise ProviderError("Для режима предоставленного контекста нужны собранные материалы")
            parts = []
            for index, source in enumerate(request.context, 1):
                parts.append(
                    f"[Материал {index}] {source.get('title') or 'Без заголовка'}\n"
                    f"URL: {source.get('url', '')}\n"
                    f"Дата публикации/обновления: {source.get('published_at') or 'не указана'}\n"
                    f"Текст:\n{source.get('text', '')}"
                )
            instructions = (
                "Answer the user's question using the provided materials. Distinguish claims in the materials "
                "from your own inferences. Cite material URLs. If the materials do not support an answer, say so."
            )
            return f"Вопрос пользователя:\n{request.question}\n\nМатериалы официального сайта:\n" + "\n\n".join(parts), instructions
        raise UnsupportedModeError(f"Неизвестный режим исследования: {request.mode}")

    async def generate(self, request: ProviderRequest) -> ProviderResponse:
        if not self.api_key:
            raise ProviderError("Не задан ANTHROPIC_API_KEY в файле .env")
        if not request.model.strip():
            raise ProviderError("Не указана модель Anthropic")
        content, system = self._content(request)
        system = request.instructions or system
        payload: dict[str, Any] = {
            "model": request.model,
            "max_tokens": int(os.getenv("ANTHROPIC_MAX_TOKENS", "4096")),
            "messages": [{"role": "user", "content": content}],
        }
        if system:
            payload["system"] = system
        if request.mode == "web_search":
            payload["tools"] = [{"type": "web_search_20250305", "name": "web_search"}]
        protected = {"model", "messages", "system", "tools"}.intersection(request.parameters)
        if protected:
            raise ProviderError(f"Параметры запроса не должны переопределять: {', '.join(sorted(protected))}")
        payload.update(request.parameters)

        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": os.getenv("ANTHROPIC_VERSION", "2023-06-01"),
            "content-type": "application/json",
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post("https://api.anthropic.com/v1/messages", headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderError(f"Anthropic: превышено время ожидания ({self.timeout:g} сек.)") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Anthropic: ошибка соединения ({type(exc).__name__})") from exc
        if response.is_error:
            detail = ""
            try:
                detail = str(response.json().get("error", {}).get("message", ""))[:500]
            except (ValueError, AttributeError):
                pass
            raise ProviderError(f"Anthropic API вернул HTTP {response.status_code}: {detail or 'ошибка запроса'}")
        try:
            body = response.json()
        except ValueError as exc:
            raise ProviderError("Anthropic вернул ответ в неподдерживаемом формате JSON") from exc
        text, sources, searched, search_error = self._parse_response(body)
        if request.mode == "web_search" and search_error:
            raise ProviderError(f"Anthropic web search: {search_error}")
        if request.mode == "web_search" and not searched:
            raise ProviderError("Anthropic не выполнил веб-поиск в ответе; режим не засчитан")
        if not text:
            raise ProviderError("Anthropic завершил запрос без текстового ответа")
        params = {"model": request.model, "mode": request.mode, **request.parameters}
        if request.mode == "web_search":
            params["tool"] = "web_search_20250305"
        if request.mode == "provided_context":
            params["context_source_count"] = len(request.context)
        return ProviderResponse(self.name, request.model, request.mode, text, sources, params, body)

    @staticmethod
    def _parse_response(body: dict[str, Any]) -> tuple[str, list[dict[str, str]], bool, str | None]:
        texts: list[str] = []
        sources: list[dict[str, str]] = []
        searched = False
        search_error = None
        for block in body.get("content", []):
            if block.get("type") == "server_tool_use" and block.get("name") == "web_search":
                searched = True
            if block.get("type") == "web_search_tool_result":
                searched = True
                result = block.get("content")
                if isinstance(result, dict) and result.get("type") == "web_search_tool_result_error":
                    search_error = result.get("error_code", "unknown search error")
                elif isinstance(result, list):
                    for item in result:
                        if item.get("type") == "web_search_result" and item.get("url"):
                            sources.append({"url": item["url"], "title": item.get("title", "")})
            if block.get("type") == "text":
                texts.append(block.get("text", ""))
                for citation in block.get("citations", []) or []:
                    if citation.get("type") == "web_search_result_location" and citation.get("url"):
                        source = {"url": citation["url"], "title": citation.get("title", "")}
                        if source not in sources:
                            sources.append(source)
        return "\n".join(part for part in texts if part).strip(), sources, searched, search_error
