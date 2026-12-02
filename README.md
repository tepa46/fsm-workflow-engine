# fsm-workflow-engine

Исполнитель конечных автоматов над объектами из YAML-конфигурации. Учебный вариант — заказ на поставку стандартной продукции.

## Установка и запуск

Нужны Python 3.10+ и `uv`. Команды выполняются из корня репозитория.

```bash
uv sync
uv run pytest
uv run fsm-workflow snapshot
uv run fsm-workflow-tui configs/sample_config.yaml
```

Для CLI путь к конфигурации задаётся через `--config` перед подкомандой. Каждый вызов CLI создаёт новую сессию. В одной сессии CLI можно выполнить цепочку через `fsm-workflow run start:ivanov:order-1 act:ivanov:order-1:submit`.

CLI и TUI также можно запустить как модули.

```bash
uv run python -m fsm_workflow_engine.cli snapshot
uv run python -m fsm_workflow_engine.ui configs/sample_config.yaml
```

Для CLI также доступен запуск через `uv run python cli.py`.

## Структура проекта

```text
src/fsm_workflow_engine/
├── objects/       # Типы, значения и ограничения параметров
├── evaluation/    # Выражения, операторы, агрегаторы и вычисление условий
├── engine/        # Модели процессов, команды, переходы и результаты
├── audit/         # Журнал команд в памяти и JSONL
├── parser/        # Загрузка и разбор YAML в parser.py
├── services/      # Сессия исполнения для CLI, TUI и API
├── api/           # Контракт будущего HTTP API
├── ui/            # Терминальный интерфейс
└── cli/           # Команды и точка входа CLI
```

Демонстрационная конфигурация лежит в `configs/`, автоматические проверки — в `tests/`. Карта модулей и поток команд описаны в [docs/architecture.md](docs/architecture.md).
