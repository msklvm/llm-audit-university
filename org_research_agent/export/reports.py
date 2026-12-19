"""Экспорт сохранённого запуска в Markdown или JSON без повторных вызовов моделей."""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy.orm import sessionmaker

from org_research_agent.services.history import get_run
from org_research_agent.storage.database import AnalysisReport, ResponseSummary, make_engine


def export_run(run_id: int, format_name: str, output: str | None = None) -> Path:
    if format_name not in {"markdown", "json"}:
        raise ValueError("Формат должен быть markdown или json")
    data = get_run(run_id)
    Session = sessionmaker(bind=make_engine())
    with Session() as session:
        response_ids = [item["id"] for item in data["responses"]]
        summaries = session.query(ResponseSummary).filter(
            ResponseSummary.response_id.in_(response_ids or [-1])
        ).all()
        data["summaries"] = [
            {
                "response_id": item.response_id,
                "summary": item.summary,
                "key_points": item.key_points,
                "mentioned_facts": item.mentioned_facts,
                "completeness": item.completeness,
            }
            for item in summaries
        ]
        report = session.query(AnalysisReport).filter_by(run_id=run_id).order_by(AnalysisReport.id.desc()).first()
        data["analysis_report"] = None if report is None else {
            "provider": report.analyst_provider,
            "model": report.analyst_model,
            "markdown": report.report_markdown,
        }

    if format_name == "json":
        rendered = json.dumps(data, ensure_ascii=False, indent=2)
        extension = "json"
    else:
        lines = [
            f"# Исследование {run_id}: {data['short_name']}",
            "",
            f"- Организация: {data['organization']}",
            f"- Вопрос: {data['question']}",
            f"- Режим: {data['mode']}",
            f"- Статус: {data['status']}",
            "",
            "## Оригинальные ответы",
        ]
        summary_map = {item["response_id"]: item for item in data["summaries"]}
        for item in data["responses"]:
            lines.extend([
                "",
                f"### {item['provider']} / {item['model']} — {item['status']}",
                f"Фактически использованный режим: {item['mode']}",
                "",
                "#### Краткая выжимка",
                summary_map.get(item["id"], {}).get("summary", "Не создана"),
                "",
                "#### Полный оригинал",
                item["original_text"] or item.get("error") or "Ответ отсутствует",
                "",
                "#### Источники",
                *([f"- [{source.get('title') or source['url']}]({source['url']})" for source in item["sources"]] or ["Источники не возвращены провайдером."]),
            ])
        if data["analysis_report"]:
            lines.extend(["", "## Сравнительный аналитический отчёт", "", data["analysis_report"]["markdown"]])
        if data["official_materials"]:
            lines.extend(["", "## Сохранённые материалы официального сайта"])
            for material in data["official_materials"]:
                lines.extend([
                    "",
                    f"### {material['title'] or material['url']}",
                    f"- URL: {material['url']}",
                    f"- Тип: {material['type']}; статус: {material['status']}",
                    f"- Дата публикации/обновления: {material['published_at'] or 'не указана'}",
                    "",
                    material["text"] or "Текст не извлечён.",
                ])
        rendered = "\n".join(lines) + "\n"
        extension = "md"

    target = Path(output).expanduser() if output else Path("reports") / f"run-{run_id}.{extension}"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(rendered, encoding="utf-8")
    return target.resolve()
