"""Командная строка для взаимодействия с агентом через Codex и терминал."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

from org_research_agent.config import load_yaml_catalog
from org_research_agent.storage.database import initialize_database


PROVIDER_KEYS = {
    "OpenAI": "OPENAI_API_KEY",
    "DeepSeek": "DEEPSEEK_API_KEY",
    "Anthropic": "ANTHROPIC_API_KEY",
    "Google": "GOOGLE_API_KEY",
    "YandexGPT": "YANDEX_API_KEY",
    "GigaChat": "GIGACHAT_CREDENTIALS",
}
PROVIDER_MODELS = {"OpenAI": "OPENAI_MODEL", "Anthropic": "ANTHROPIC_MODEL", "YandexGPT": "YANDEX_MODEL"}


def main() -> None:
    parser = argparse.ArgumentParser(prog="org-research", description="Исследование знаний LLM об организациях")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="Создать локальную базу и загрузить справочник организаций")
    org = commands.add_parser("org", help="Работа со справочником организаций")
    org.add_subparsers(dest="org_command", required=True).add_parser("list", help="Показать организации")
    commands.add_parser("providers", help="Показать настроенные ключи провайдеров")
    collect = commands.add_parser("collect", help="Собрать сведения с официального сайта")
    collect.add_argument("organization_id", help="Идентификатор из команды org list")
    collect.add_argument("--max-pages", type=int, default=100)
    research = commands.add_parser("research", help="Опросить настроенные модели OpenAI")
    research.add_argument("organization_id", help="Идентификатор из команды org list")
    research.add_argument("--question", required=True, help="Исследовательский вопрос")
    research.add_argument("--mode", required=True, choices=("knowledge", "web_search", "provided_context"))
    research.add_argument("--model", action="append", help="Модель OpenAI; можно указать несколько раз")
    research.add_argument("--provider", choices=("openai", "anthropic", "yandex_cloud"), default="openai")
    research.add_argument("--target", action="append", help="Цель provider:model-id; можно указать несколько раз")
    research.add_argument("--dimension", action="append", default=[], help="ID направления; можно указать несколько раз")
    analyze = commands.add_parser("analyze", help="Создать выжимки и сравнительный отчёт из сохранённого запуска")
    analyze.add_argument("run_id", type=int)
    analyze.add_argument("--provider", choices=("openai", "anthropic", "yandex_cloud"), default="openai")
    analyze.add_argument("--model", help="Модель аналитика; по умолчанию берётся из .env")
    history = commands.add_parser("history", help="Показать предыдущие запуски")
    history.add_argument("--limit", type=int, default=20)
    show = commands.add_parser("show", help="Показать детали и оригиналы запуска")
    show.add_argument("run_id", type=int)
    export = commands.add_parser("export", help="Экспортировать запуск в Markdown или JSON")
    export.add_argument("run_id", type=int)
    export.add_argument("--format", choices=("markdown", "json"), required=True)
    export.add_argument("--output", help="Путь назначения; по умолчанию reports/run-ID.md или .json")
    args = parser.parse_args()

    if args.command == "init":
        Path("data").mkdir(exist_ok=True)
        initialize_database()
        print("База данных готова; справочник организаций загружен.")
    elif args.command == "org":
        for item in load_yaml_catalog("organizations.yaml", "organizations"):
            print(f"{item['id']:<10} {item['short_name']:<14} {item['name']}")
    elif args.command == "providers":
        for provider, key in PROVIDER_KEYS.items():
            state = "ключ задан" if os.getenv(key) else "ключ не задан"
            model_key = PROVIDER_MODELS.get(provider)
            model = f", модель: {os.getenv(model_key)}" if model_key and os.getenv(model_key) else ""
            print(f"{provider:<12} {state}{model}")
    elif args.command == "collect":
        from org_research_agent.services.collection import collect_organization

        start_url, count, error = collect_organization(args.organization_id, args.max_pages)
        if error:
            print(f"Сбор не начат: {error}")
        else:
            print(f"Стартовая страница: {start_url}")
            print(f"Материалов сохранено: {count}")
    elif args.command == "research":
        from org_research_agent.services.research import run_research

        targets = None
        if args.target:
            targets = []
            for value in args.target:
                if ":" not in value:
                    parser.error(f"--target должен иметь вид provider:model-id, получено: {value!r}")
                provider_name, model_name = value.split(":", 1)
                if not provider_name or not model_name:
                    parser.error(f"--target должен включать провайдера и модель: {value!r}")
                targets.append((provider_name.lower(), model_name))
        elif args.model:
            targets = [(args.provider, model_name) for model_name in args.model]
        result = asyncio.run(run_research(
            args.organization_id,
            args.question,
            args.mode,
            None,
            args.dimension,
            targets,
        ))
        print(f"Исследование {result['research_id']}, запуск {result['run_id']}: {result['status']}")
        for item in result["responses"]:
            suffix = f" — {item['error']}" if item["error"] else ""
            print(f"{item['provider']} / {item['model']}: {item['status']}{suffix}")
    elif args.command == "analyze":
        from org_research_agent.services.analysis import analyze_run

        report_id = asyncio.run(analyze_run(args.run_id, args.provider, args.model))
        print(f"Аналитический отчёт сохранён. ID: {report_id}")
    elif args.command == "history":
        from org_research_agent.services.history import list_runs

        for item in list_runs(args.limit):
            print(f"{item['run_id']:>5}  {item['organization']:<14} {item['mode']:<16} {item['status']:<16} {item['question']}")
    elif args.command == "show":
        from org_research_agent.services.history import get_run

        print(json.dumps(get_run(args.run_id), ensure_ascii=False, indent=2))
    elif args.command == "export":
        from org_research_agent.export.reports import export_run

        path = export_run(args.run_id, args.format, args.output)
        print(f"Экспорт сохранён: {path}")


if __name__ == "__main__":
    main()
