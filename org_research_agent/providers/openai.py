"""Адаптер OpenAI Responses API для знаний, веб-поиска и предоставленного контекста."""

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


class OpenAIProvider:
    name = "openai"
    api_key_env = "OPENAI_API_KEY"
    endpoint = "https://api.openai.com/v1/responses"
    auth_prefix = "Bearer"
    supports_web_search = True

    def __init__(self, api_key: str | None = None, timeout: float = 240.0):
        self.api_key = api_key if api_key is not None else os.getenv(self.api_key_env, "")
        self.timeout = timeout

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(web_search=self.supports_web_search, provided_context=True)

    def effective_model(self, model: str) -> str:
        return model

    @staticmethod
    def _input(request: ProviderRequest) -> tuple[str, str | None]:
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
            pieces = []
            for index, source in enumerate(request.context, 1):
                pieces.append(
                    f"[Материал {index}] {source.get('title') or 'Без заголовка'}\n"
                    f"URL: {source.get('url', '')}\n"
                    f"Дата публикации/обновления: {source.get('published_at') or 'не указана'}\n"
                    f"Текст:\n{source.get('text', '')}"
                )
            instructions = (
                "Answer the user's question using the provided materials. Distinguish claims in the materials "
                "from your own inferences. Cite material URLs. If the materials do not support an answer, say so."
            )
            return f"Вопрос пользователя:\n{request.question}\n\nМатериалы официального сайта:\n" + "\n\n".join(pieces), instructions
        raise UnsupportedModeError(f"Неизвестный режим исследования: {request.mode}")

    async def generate(self, request: ProviderRequest) -> ProviderResponse:
        if not self.api_key:
            raise ProviderError(f"Не задан {self.api_key_env} в файле .env")
        if not request.model.strip():
            raise ProviderError(f"Не указана модель провайдера {self.name}")
        if request.mode == "web_search" and not self.supports_web_search:
            raise UnsupportedModeError(f"Провайдер {self.name} не поддерживает встроенный веб-поиск")

        user_input, instructions = self._input(request)
        instructions = request.instructions or instructions
        effective_model = self.effective_model(request.model)
        payload: dict[str, Any] = {"model": effective_model, "input": user_input}
        if instructions:
            payload["instructions"] = instructions
        if request.mode == "web_search":
            payload["tools"] = [{"type": "web_search"}]
        protected = {"model", "input", "instructions", "tools"}.intersection(request.parameters)
        if protected:
            raise ProviderError(f"Параметры запроса не должны переопределять: {', '.join(sorted(protected))}")
        payload.update(request.parameters)

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                response = await client.post(
                    self.endpoint,
                    headers={"Authorization": f"{self.auth_prefix} {self.api_key}", "Content-Type": "application/json"},
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            raise ProviderError(f"{self.name}: превышено время ожидания ({self.timeout:g} сек.)") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"{self.name}: ошибка соединения ({type(exc).__name__})") from exc

        if response.is_error:
            detail = ""
            try:
                error_body = response.json()
                error = error_body.get("error", {})
                if isinstance(error, dict):
                    detail = str(error.get("message", ""))
                detail = detail or str(error_body.get("message", ""))
                if not detail and isinstance(error_body.get("details"), list) and error_body["details"]:
                    first_detail = error_body["details"][0]
                    if isinstance(first_detail, dict):
                        detail = str(first_detail.get("message", ""))
                detail = detail[:500]
            except (ValueError, AttributeError):
                pass
            raise ProviderError(f"API {self.name} вернул HTTP {response.status_code}: {detail or 'ошибка запроса'}")

        try:
            body = response.json()
        except ValueError as exc:
            raise ProviderError(f"{self.name} вернул ответ в неподдерживаемом формате JSON") from exc
        text, sources = self._parse_response(body)
        if request.mode == "web_search" and not self._did_web_search(body):
            raise ProviderError(f"{self.name} не выполнил веб-поиск в ответе; режим не засчитан")
        if not text:
            raise ProviderError(f"{self.name} завершил запрос без текстового ответа")

        params = {"model": request.model, "effective_model": effective_model, "mode": request.mode, **request.parameters}
        if request.mode == "web_search":
            params["tool"] = "web_search"
        if request.mode == "provided_context":
            params["context_source_count"] = len(request.context)
        return ProviderResponse(self.name, request.model, request.mode, text, sources, params, body)

    @staticmethod
    def _did_web_search(body: dict[str, Any]) -> bool:
        return any(
            item.get("type") == "web_search_call" and item.get("status") == "completed"
            for item in body.get("output", [])
        )

    @staticmethod
    def _parse_response(body: dict[str, Any]) -> tuple[str, list[dict[str, str]]]:
        texts: list[str] = []
        sources: list[dict[str, str]] = []
        for item in body.get("output", []):
            if item.get("type") != "message":
                continue
            for content in item.get("content", []):
                if content.get("type") != "output_text":
                    continue
                if content.get("text"):
                    texts.append(content["text"])
                for annotation in content.get("annotations", []):
                    if annotation.get("type") == "url_citation" and annotation.get("url"):
                        source = {
                            "url": annotation["url"],
                            "title": annotation.get("title", ""),
                        }
                        if source not in sources:
                            sources.append(source)
        return "\n".join(texts).strip(), sources
