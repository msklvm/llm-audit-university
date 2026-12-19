"""Сводки ответов и сравнительный ИИ-анализ сохранённого запуска."""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

from sqlalchemy.orm import sessionmaker

from org_research_agent.config import load_yaml_catalog
from org_research_agent.providers.anthropic import AnthropicProvider
from org_research_agent.providers.base import ProviderRequest, ProviderResponse
from org_research_agent.providers.openai import OpenAIProvider
from org_research_agent.providers.yandex import YandexProvider
from org_research_agent.storage.database import (
    AnalysisReport,
    ModelResponse,
    Organization,
    Research,
    ResearchRun,
    ResponseSummary,
    SourceMaterial,
    make_engine,
)


PROVIDERS = {"openai": OpenAIProvider, "anthropic": AnthropicProvider, "yandex_cloud": YandexProvider}


def _configured_model(provider: str, explicit: str | None) -> str:
    model_env = {"openai": "OPENAI_MODEL", "anthropic": "ANTHROPIC_MODEL", "yandex_cloud": "YANDEX_MODEL"}[provider]
    model = (explicit or os.getenv(model_env, "")).strip()
    if not model:
        raise ValueError(f"Не указана модель аналитика {provider}; задайте --model или {model_env} в .env")
    return model


def _parse_summary(text: str) -> dict[str, Any]:
    try:
        value = json.loads(text)
        if isinstance(value, dict) and isinstance(value.get("summary"), str):
            return {
                "summary": value["summary"],
                "key_points": value.get("key_points", []) if isinstance(value.get("key_points", []), list) else [],
                "mentioned_facts": value.get("mentioned_facts", []) if isinstance(value.get("mentioned_facts", []), list) else [],
                "completeness": str(value.get("completeness", ""))[:100] or None,
            }
    except ValueError:
        pass
    return {"summary": text, "key_points": [], "mentioned_facts": [], "completeness": None}


async def analyze_run(run_id: int, analyst_provider: str = "openai", analyst_model: str | None = None) -> int:
    if analyst_provider not in PROVIDERS:
        raise ValueError(f"Провайдер аналитика пока не подключён: {analyst_provider}")
    model = _configured_model(analyst_provider, analyst_model)
    provider = PROVIDERS[analyst_provider]()
    Session = sessionmaker(bind=make_engine())
    with Session() as session:
        run = session.get(ResearchRun, run_id)
        if run is None:
            raise ValueError(f"Не найден запуск {run_id}")
        research = session.get(Research, run.research_id)
        target_ids = run.target_organizations or [run.organization_id]
        organizations = session.query(Organization).filter(Organization.id.in_(target_ids)).all()
        organization_names = [organization.name for organization in organizations]
        responses = session.query(ModelResponse).filter_by(run_id=run_id).order_by(ModelResponse.id).all()
        materials = session.query(SourceMaterial).filter(
            SourceMaterial.organization_id.in_(target_ids), SourceMaterial.status == "success"
        ).all()
        org_short_names = {organization.id: organization.short_name for organization in organizations}
        dimensions = {item["id"]: item["name"] for item in load_yaml_catalog("research_dimensions.yaml", "dimensions")}
        saved_summaries = {
            summary.response_id: summary
            for summary in session.query(ResponseSummary).filter(
                ResponseSummary.response_id.in_([response.id for response in responses] or [-1])
            ).all()
        }
        run_info = {"question": research.question, "mode": research.mode, "dimensions": research.dimensions}
        org_info = {"id": target_ids, "name": organization_names, "short_name": [org_short_names[item] for item in target_ids if item in org_short_names]}
        response_data = [
            {
                "id": response.id,
                "provider": response.provider,
                "model": response.model,
                "status": response.status,
                "text": response.original_text or "",
                "sources": response.sources or [],
                "summary": saved_summaries.get(response.id).summary if response.id in saved_summaries else None,
                "summary_id": saved_summaries.get(response.id).id if response.id in saved_summaries else None,
            }
            for response in responses
        ]
        site_materials = [
            {
                "title": f"{org_short_names.get(material.organization_id, material.organization_id)} — {material.title or ''}",
                "url": material.url,
                "published_at": material.published_at or "",
                "text": material.extracted_text,
            }
            for material in materials if material.extracted_text.strip()
        ]
    successful = [item for item in response_data if item["status"] == "success" and item["text"]]
    if not successful:
        raise ValueError("В запуске нет успешных ответов для анализа")

    async def summarize(item: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        prompt = "Подготовь краткую выжимку, тезисы, факты и оценку полноты оригинального ответа. "
        prompt += "Верни только JSON с полями summary (строка), key_points (строки), mentioned_facts (массив), completeness (строка)."
        context = [{"title": f"Оригинальный ответ {item['provider']} / {item['model']}", "url": "", "text": item["text"]}]
        result: ProviderResponse = await provider.generate(ProviderRequest(
            question=prompt,
            model=model,
            mode="provided_context",
            context=context,
            instructions="Summarize only the supplied original response. Do not fact-check or add claims. Output valid JSON only.",
        ))
        return item["id"], _parse_summary(result.text)

    summaries_to_save: dict[int, dict[str, Any]] = {}
    pending = [item for item in successful if not item["summary"]]
    if pending:
        summary_results = await asyncio.gather(*(summarize(item) for item in pending), return_exceptions=True)
        failures = [result for result in summary_results if isinstance(result, Exception)]
        for result in summary_results:
            if not isinstance(result, Exception):
                response_id, summary = result
                summaries_to_save[response_id] = summary
        if failures and not summaries_to_save and len(pending) == len(successful):
            raise RuntimeError(f"Не удалось создать сводки: {failures[0]}")

    for item in successful:
        if item["summary"]:
            item["summary"] = item["summary"]
        elif item["id"] in summaries_to_save:
            item["summary"] = summaries_to_save[item["id"]]["summary"]

    if summaries_to_save:
        with Session.begin() as session:
            for response_id, summary in summaries_to_save.items():
                session.add(ResponseSummary(
                    response_id=response_id,
                    summary=summary["summary"],
                    key_points=summary["key_points"],
                    mentioned_facts=summary["mentioned_facts"],
                    completeness=summary["completeness"],
                ))

    category_list = [f"- {key}: {value}" for key, value in dimensions.items()]
    direction_ids = run_info["dimensions"] or list(dimensions)
    selected_directions = [f"- {key}: {dimensions.get(key, key)}" for key in direction_ids]
    comparison_data = []
    for item in response_data:
        if item["status"] == "success":
            summary = item.get("summary") or summaries_to_save.get(item["id"], {}).get("summary", "")
            comparison_data.append(
                f"### {item['provider']} / {item['model']}\n"
                f"Краткая выжимка: {summary or 'не создана'}\n"
                f"Источники модели: {json.dumps(item['sources'], ensure_ascii=False)}\n"
                f"Оригинал (не изменять):\n{item['text']}"
            )
        else:
            comparison_data.append(f"### {item['provider']} / {item['model']}\nСтатус: {item['status']}")
    context = [
        {"title": "Исследовательские ответы", "url": "", "text": "\n\n".join(comparison_data)},
        *site_materials,
    ]
    prompt = (
        f"Исследовательский вопрос: {run_info['question']}\nОрганизации: {', '.join(org_info['name'])}\n"
        f"Режим исследования: {run_info['mode']}\nНаправления, выбранные пользователем:\n"
        f"{chr(10).join(selected_directions)}\nВсе доступные направления:\n{chr(10).join(category_list)}\n\n"
        "Сформируй сравнительный отчёт Markdown строго с разделами:\n"
        "1. Общая картина\n2. Сравнение ответов\n3. Совпадения и расхождения\n"
        "4. Анализ по направлениям\n5. Потенциальные фактические ошибки\n"
        "6. Недостающие сведения\n7. Итоговые выводы\n\n"
        "Разделяй подтверждённую ошибку, вероятную ошибку, устаревшие сведения и отсутствие доказательств. "
        "Ссылайся только на URL из предоставленных материалов или ответов. Не считай выводы аналитика эталоном. "
        "Отделяй факты от оценок, указывай ограничения и уверенность. Оригиналы ответов не переписывай."
    )
    report_response = await provider.generate(ProviderRequest(
        question=prompt,
        model=model,
        mode="provided_context",
        context=context,
        instructions="You are a cautious research analyst. Compare supplied responses against official materials when available. Never invent sources or claim unverified facts are proven.",
    ))

    with Session.begin() as session:
        report = AnalysisReport(
            run_id=run_id,
            analyst_provider=analyst_provider,
            analyst_model=model,
            report_markdown=report_response.text,
        )
        session.add(report)
        session.flush()
        report_id = report.id
    return report_id
