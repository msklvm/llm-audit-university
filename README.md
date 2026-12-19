# Исследовательский агент знаний LLM об организациях

Python-прототип для сохранения и сравнения ответов языковых моделей об университетах и научных организациях. Бизнес-логика будет отделена от интерфейса Codex; сейчас подготовлен базовый CLI и локальное хранилище.

## Установка

Нужен Python 3.9 или новее.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[collector,dev]'
```

Настройки находятся в корневом файле `.env`. В нём можно задать ключи и имена моделей для подключённых провайдеров. Файл уже подготовлен и исключён из Git. `.env.example` показывает доступные переменные. Оставьте ключи пустыми, пока не готовы подключить соответствующий провайдер.

Для текущих адаптеров заполните `OPENAI_API_KEY` и `OPENAI_MODEL`, `ANTHROPIC_API_KEY` и `ANTHROPIC_MODEL`, либо Yandex Cloud `YANDEX_API_KEY`, `YANDEX_FOLDER_ID` и `YANDEX_MODEL`. Укажите ID модели, доступной вашему API-аккаунту.

## Первые команды

```bash
org-research init
org-research org list
org-research providers
org-research collect tpu --max-pages 100
org-research research tpu --question "Какие научные направления развивает ТПУ?" --mode knowledge --target "openai:$OPENAI_MODEL" --target "anthropic:$ANTHROPIC_MODEL"
org-research analyze 1
org-research history
org-research show 1
org-research export 1 --format markdown
```

`init` создаёт SQLite-базу `data/research.sqlite3` и загружает организации из `config/organizations.yaml`. Направления исследований настраиваются в `config/research_dimensions.yaml`.

Команда `collect` обращается к официальному сайту из справочника и сохраняет тексты HTML/PDF в SQLite. Глубина ограничена двумя переходами, переходы на другой домен блокируются. Команда `research` поддерживает OpenAI Responses API, Anthropic Messages API и Yandex Cloud AI Studio Responses API, отправляет выбранные цели параллельно и сохраняет оригиналы, параметры без ключей, статусы и ссылки. Для `provided_context` предварительно выполните сбор материалов. Встроенный веб-поиск доступен у OpenAI и Anthropic; режим считается успешным только если API действительно вернул вызов инструмента поиска.

Вместо идентификатора организации можно указать `all-universities`: это все образовательные организации из справочника; Институт географии им. В.Б. Сочавы СО РАН в этот список не входит.

## Статус прототипа

Доступны каркас конфигурации, справочники, локальная база, сбор официальных материалов, адаптеры OpenAI, Anthropic и Yandex Cloud, создание сводок и сравнительных отчётов, история и экспорт. Реальный вызов API требует заполненного ключа и ID модели; для Yandex Cloud также нужен Folder ID.

Подробный план этапов: [ПЛАН.md](ПЛАН.md).
