# fsm-workflow-engine

Движок конечных автоматов. Объекты, роли и переходы задаются в YAML.

## Установка и запуск

Нужны Python 3.10+ и `uv`. Из корня репозитория выполните `uv sync`.

**3-1-1, вариант 3** — заказ на поставку стандартной продукции.

```bash
uv run fsm-workflow-tui configs/3-1-1/order_workflow.yaml
```

**3-1-2** — подготовка заказа и проверка заказчика.

```bash
uv run fsm-workflow-tui configs/3-1-2/interacting_orders.yaml
```

В TUI выберите объект клавишей Enter, нажмите `s` для запуска процесса. Клавиша `u` переключает пользователя.

В CLI каждый вызов начинает новую сессию. Чтобы выполнить несколько действий над одним экземпляром, передайте их одной команде `run`.

```bash
uv run fsm-workflow --config configs/sample_config.yaml run \
  start:ivanov:order-1 act:ivanov:order-1:submit act:ivanov:order-1:approve
```

Тесты запускаются командой `uv run pytest`. Описание модулей и выполнения команд — в [docs/architecture.md](docs/architecture.md).
