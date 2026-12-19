"""Yandex Cloud AI Studio через OpenAI-compatible Responses API."""

from __future__ import annotations

import os

from org_research_agent.providers.base import ProviderCapabilities, ProviderError
from org_research_agent.providers.openai import OpenAIProvider


class YandexProvider(OpenAIProvider):
    name = "yandex_cloud"
    api_key_env = "YANDEX_API_KEY"
    endpoint = "https://ai.api.cloud.yandex.net/v1/responses"
    auth_prefix = "Api-Key"
    supports_web_search = False

    def __init__(self, api_key: str | None = None, folder_id: str | None = None, timeout: float = 240.0):
        super().__init__(api_key=api_key, timeout=timeout)
        self.folder_id = folder_id if folder_id is not None else os.getenv("YANDEX_FOLDER_ID", "")

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(web_search=False, provided_context=True)

    def effective_model(self, model: str) -> str:
        if not self.folder_id.strip():
            raise ProviderError("Не задан YANDEX_FOLDER_ID в файле .env")
        if model.startswith("gpt://"):
            return model
        return f"gpt://{self.folder_id.strip()}/{model.strip()}"
