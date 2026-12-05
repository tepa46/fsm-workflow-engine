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
├── domain/        # Конфигурация, пользователи и доменные модели
│   ├── objects/   # Типы, значения и ограничения параметров
│   ├── conditions/ # Выражения, предикаты и проверки значений
│   └── processes/ # Шаблоны, переходы и экземпляры процессов
├── evaluation/    # Вычисление условий, реестр операторов и агрегатов
├── engine/        # ProcessService, команды и выполнение переходов
├── audit/         # Журнал команд в памяти и JSONL
├── parser/        # Загрузка и разбор YAML в parser.py
├── services/      # Сессия исполнения для CLI, TUI и API
├── api/           # Контракт будущего HTTP API
├── ui/            # Терминальный интерфейс
└── cli/           # Команды и точка входа CLI
```

Демонстрационная конфигурация лежит в `configs/`, автоматические проверки — в `tests/`. Карта модулей и поток команд описаны в [docs/architecture.md](docs/architecture.md).

Из Python приложение запускают через `WorkflowSession.from_yaml(...)`. При работе с уже собранными моделями можно создать `ProcessService` из пакета `fsm_workflow_engine.engine` и передавать ему команды через `execute(command)`.

## Взаимодействующие процессы (3-1-2)

В конфигурации `configs/interacting_orders.yaml` Иванов управляет заказом, Петров проверяет фирму-заказчика. Запустите всю последовательность в одной сессии из корня проекта.

```bash
uv run fsm-workflow --config configs/interacting_orders.yaml --audit-log interaction.jsonl run \
  start:ivanov:order-1 start:petrov:company-1 act:ivanov:order-1:submit \
  act:petrov:company-1:approve act:ivanov:order-1:submit act:petrov:company-1:revise \
  act:petrov:company-1:approve act:ivanov:order-1:submit act:ivanov:order-1:confirm
```

Первый `submit` получает отказ. После одобрения повторный `submit` переводит заказ в `ready`. Команда `revise` возвращает фирму на проверку и порождает `customer_changed`. Заказ автоматически возвращается в `preparing`, его последнее пользовательское действие остаётся `submit`. Последние три команды завершают заказ. В журнале будет девять записей команд и одна запись доставки с идентификатором породившей команды в `caused_by`. Для интерактивного запуска используйте `uv run fsm-workflow-tui configs/interacting_orders.yaml`.
