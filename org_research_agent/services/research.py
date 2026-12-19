"""Сценарий исследования с параллельным опросом моделей и неизменяемыми оригиналами."""

from __future__ import annotations

import asyncio
import os
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import sessionmaker

from org_research_agent.config import load_yaml_catalog
from org_research_agent.providers.base import ProviderRequest, ProviderResponse
from org_research_agent.providers.anthropic import AnthropicProvider
from org_research_agent.providers.openai import OpenAIProvider
from org_research_agent.providers.yandex import YandexProvider
from org_research_agent.storage.database import (
    ModelResponse,
    Research,
    ResearchRun,
    SourceMaterial,
    make_engine,
)


async def run_research(
    organization_id: str | list[str],
    question: str,
    mode: str,
    models: list[str] | None = None,
    dimensions: list[str] | None = None,
    targets: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    if not question.strip():
        raise ValueError("Исследовательский вопрос не должен быть пустым")
    if mode not in {"knowledge", "web_search", "provided_context"}:
        raise ValueError(f"Неизвестный режим: {mode}")
    organizations = {item["id"]: item for item in load_yaml_catalog("organizations.yaml", "organizations")}
    if organization_id == "all-universities":
        organization_ids = [item["id"] for item in organizations.values() if item.get("is_educational_organization")]
    elif isinstance(organization_id, str):
        organization_ids = [organization_id]
    else:
        organization_ids = list(dict.fromkeys(organization_id))
    unknown = set(organization_ids) - set(organizations)
    if unknown:
        raise ValueError(f"Неизвестные организации: {', '.join(sorted(unknown))}")
    if not organization_ids:
        raise ValueError("Не выбраны организации для исследования")
    selected_targets = targets or [("openai", model) for model in (models or [])]
    if not selected_targets:
        selected_targets = [
            (provider, model)
            for provider, env_name in (
                ("openai", "OPENAI_MODEL"),
                ("anthropic", "ANTHROPIC_MODEL"),
                ("yandex_cloud", "YANDEX_MODEL"),
            )
            if (model := os.getenv(env_name, "").strip())
        ]
    if not selected_targets:
        raise ValueError("Укажите --model/--target или заполните ID модели в .env")
    unsupported = {provider for provider, _model in selected_targets} - {"openai", "anthropic", "yandex_cloud"}
    if unsupported:
        raise ValueError(f"Провайдер пока не подключён: {', '.join(sorted(unsupported))}")

    engine = make_engine()
    Session = sessionmaker(bind=engine)
    with Session.begin() as session:
        research = Research(question=question, mode=mode, dimensions=dimensions or [])
        session.add(research)
        session.flush()
        run = ResearchRun(
            research_id=research.id,
            organization_id=organization_ids[0],
            target_organizations=organization_ids,
            status="running",
        )
        session.add(run)
        session.flush()
        research_id, run_id = research.id, run.id
        if mode == "provided_context":
            source_rows = session.query(SourceMaterial).filter(
                SourceMaterial.organization_id.in_(organization_ids), SourceMaterial.status == "success"
            ).all()
            organization_names = {item["id"]: item["short_name"] for item in organizations.values()}
            context = [
                {
                    "title": f"{organization_names.get(row.organization_id, row.organization_id)} — {row.title or ''}",
                    "url": row.url,
                    "published_at": row.published_at or "",
                    "text": row.extracted_text,
                }
                for row in source_rows if row.extracted_text.strip()
            ]
        else:
            context = []

    if mode == "provided_context" and not context:
        with Session.begin() as session:
            run = session.get(ResearchRun, run_id)
            run.status = "failed"
        raise ValueError("Нет собранных материалов для этой организации. Сначала выполните collect.")

    providers = {
        "openai": OpenAIProvider(),
        "anthropic": AnthropicProvider(),
        "yandex_cloud": YandexProvider(),
    }
    university_names = [organizations[item]["name"] for item in organization_ids]
    model_question = f"{question}\n\nОрганизация для исследования: {university_names[0]}" if len(organization_ids) == 1 else question
    if len(organization_ids) > 1:
        model_question += "\n\nСравни университеты из этого списка:\n" + "\n".join(
            f"- {name}" for name in university_names
        )

    async def ask(provider_name: str, model: str) -> tuple[str, str, datetime, datetime, ProviderResponse | None, str | None]:
        sent_at = datetime.now(timezone.utc)
        try:
            response = await providers[provider_name].generate(ProviderRequest(
                question=model_question, model=model, mode=mode, context=context
            ))
            return provider_name, model, sent_at, datetime.now(timezone.utc), response, None
        except Exception as exc:
            return provider_name, model, sent_at, datetime.now(timezone.utc), None, str(exc)

    outcomes = await asyncio.gather(*(ask(provider_name, model) for provider_name, model in selected_targets))
    success_count = sum(1 for _provider, _model, _sent, _received, response, _error in outcomes if response)
    with Session.begin() as session:
        run = session.get(ResearchRun, run_id)
        run.status = "completed" if success_count == len(outcomes) else "partial_failure" if success_count else "failed"
        for provider_name, model, sent_at, received_at, response, error in outcomes:
            if response:
                session.add(ModelResponse(
                    run_id=run_id,
                    provider=provider_name,
                    model=model,
                    mode=mode,
                    repeat_number=1,
                    request_parameters=response.parameters,
                    status="success",
                    original_text=response.text,
                    sources=response.sources,
                    sent_at=sent_at,
                    received_at=received_at,
                ))
            else:
                session.add(ModelResponse(
                    run_id=run_id,
                    provider=provider_name,
                    model=model,
                    mode=mode,
                    repeat_number=1,
                    request_parameters={"mode": mode, "model": model},
                    status="failed",
                    original_text=None,
                    sources=[],
                    sent_at=sent_at,
                    received_at=received_at,
                    error_message=error,
                ))
    return {
        "research_id": research_id,
        "run_id": run_id,
        "target_organizations": organization_ids,
        "status": "completed" if success_count == len(outcomes) else "partial_failure" if success_count else "failed",
        "responses": [
            {"provider": provider_name, "model": model, "status": "success" if response else "failed", "error": error}
            for provider_name, model, _sent, _received, response, error in outcomes
        ],
    }
