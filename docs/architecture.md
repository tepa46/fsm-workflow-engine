# Архитектура и контракт (3-1-1 и 3-1-2)

**Стек:** Python 3.10+ (рекомендуется 3.12+) + PyYAML + JSONL  
**Вариант 3:** Управление заказом на поставку стандартной продукции (`supply_order`)  
**Объектная модель:** Паттерн **Type Object** (`Type`, `CustomType`, `Value`, `CustomValue`), наследование (`parent`, полная замена переопределённого `Parameter`) и составность (`ListType`, пути и агрегаторы `all` / `any`).

Доменные модели определены в `domain/`, а записи журнала в `audit/`. Текущее состояние и последнее успешное действие хранятся в неизменяемом `ProcessInstance`. При переходе движок заменяет экземпляр в своём реестре.

---

## 1. Разделение задач и карта модулей

Пути к модулям указаны относительно `src/fsm_workflow_engine/`.

| Сторона | Модули | Классы / сущности (основа UML) | Ответственность |
|---|---|---|---|
| **Объекты** | `domain/objects/` | `Type`, `Value`, `CustomValue`, `CustomType`, `Parameter`, `Constraint` | Типы и значения, наследование параметров, состав и ограничения. |
| **Процессы и пользователи** | `domain/processes/`, `domain/users.py` | `Role`, `User`, `State`, `Transition`, `ProcessTemplate`, `ProcessInstance` | Шаблоны, описание переходов и состояние экземпляров. |
| **Условия** | `domain/conditions/`, `evaluation/` | `Expression`, предикаты, `ValueCheck`, `ConditionConfig`, `ConditionEvaluator` | Выражения определены в домене. Пакет `evaluation` содержит реестр функций и вычислитель условий для движка. |
| **Парсер** | `parser/parser.py`, `domain/configuration.py` | `load_config_yaml`, `ParsedConfig` | Парсер читает YAML, разрешает ссылки и возвращает собранную конфигурацию. |
| **Движок** | `engine/_runtime.py`, `engine/results.py` | `ProcessEngine`, `Result`, `OperationResult`, `ActionPreview` | Хранение экземпляров, проверка ролей, выполнение и предпросмотр переходов. |
| **Команды и запросы** | `engine/commands.py`, `engine/service.py` | `Command`, `StartProcessCommand`, `RunActionCommand`, `ListActionsCommand`, `ProcessService` | Сессия создаёт команды. Сервис исполняет их на своём движке и пишет в журнал результаты операций. |
| **Журнал** | `audit/audit.py` | `LogEntry`, `AuditLog`, `JsonLinesLog`, `MemoryLog` | Запись результатов в JSONL и хранение записей в памяти. |
| **Сессия** | `services/session.py`, `services/views.py` | `WorkflowSession`, `ObjectSummary` | Загрузка и обновление конфигурации, создание сервиса и представления для интерфейсов. |
| **Интерфейсы** | `cli/cli.py`, `ui/tui.py`, `api/service_contract.py` | `WorkflowTeaApp`, `WorkflowWebService` | CLI, TUI и адаптер будущего HTTP API используют общую сессию. |

---

## 2. Схема потоков и слоёв

```mermaid
flowchart LR
    YAML["YAML с моделью процесса"] --> CL["load_config_yaml"]
    CL -->|"ParsedConfig"| WS["WorkflowSession"]
    CLI["CLI"] --> API["WorkflowWebService"]
    API --> WS
    TUI["TUI"] --> WS
    WS -->|"execute(command)"| PS["ProcessService"]
    PS -->|"execute(receiver)"| CMD["Command"]
    CMD -->|"операция или запрос"| PE["ProcessEngine"]
    PE -->|"evaluate(condition, obj, processes)"| CE["ConditionEvaluator"]
    PE -->|"результат"| CMD
    CMD -->|"результат"| PS
    PS -->|"LogEntry"| AL["AuditLog"]
    PS -->|"LogEntry или данные запроса"| WS
```

---

## 3. Черновой контракт отдельного сервиса `ServiceFSM`

Эскиз самостоятельного сервиса с FIFO-очередью (`collections.deque`) и настраиваемым в рантайме конечным автоматом. Модель `ServiceMessage` находится в `domain/objects/messages.py`. В текущей реализации команды вызывают `ProcessEngine.start()` и `ProcessEngine.act()`.

### API `ServiceFSM`

```python
class ServiceFSM:
    def __init__(self, initial_state: str, audit_log: AuditLog | None = None) -> None: ...

    # Динамическая настройка автомата и обработчиков
    def add_state(self, state: str, *, final: bool = False) -> None: ...
    def add_transition(
        self,
        from_state: str,
        event: str,
        to_state: str | None = None,      # None => остаться в from_state
        *,
        predicate: Callable[[Mapping[str, Any], ServiceFSM], bool] | None = None,
    ) -> None: ...
    def register_handler(
        self,
        event: str,
        handler: Callable[[Mapping[str, Any], ServiceFSM], Any],
    ) -> None: ...

    # Работа с очередью сообщений (FIFO)
    def enqueue(self, message: ServiceMessage | Mapping[str, Any]) -> None: ...
    def process_next(self) -> LogEntry | None: ...
    def drain(self) -> list[LogEntry]: ...

```

### Правила обработки одного сообщения `ServiceMessage(event, payload)`

1. Извлечь очередное сообщение из FIFO-очереди (если очередь пуста — вернуть `None`).
2. Если текущее состояние помечено `final=True` — отклонить (`result="rejected"`), состояние не менять.
3. Найти переходы из `(current_state, event)`, для которых `predicate` (если задан) возвращает `True`:
* `0` подходящих → `result="rejected"`, состояние не менять;
* `2+` подходящих → `result="error"` (неоднозначность), состояние не менять;
* `1` подходящий → выполнить шаг.


4. Вызвать зарегистрированный `handler(message.payload, self)` (если он зарегистрирован для `event`). При исключении внутри обработчика — зафиксировать `result="error"` с текстом причины и **не менять** состояние сервиса.
5. При успешном выполнении перевести сервис в `to_state` (если задан) и записать `LogEntry` в `AuditLog`.

---

## 4. Контракт между парсером и движком

### 4.1. Типы и значения

* В пакете `domain/objects/` модуль `types.py` определяет типы и объявления параметров. `values.py` содержит значения, экземпляры пользовательских классов и `ObjectId`. `constraints.py` содержит ограничения параметров.
* Примитивы: `INTEGER`, `DECIMAL`, `STRING`, списки: `ListType(element_type)`.
* Пользовательский класс: `CustomType(id, title, parameters, parent=...)`. Пользовательские классы с одинаковым идентификатором равны и имеют одинаковый хэш.
* Значения: `Value(INTEGER, 10)`, `Value(DECIMAL, Decimal("15000.00"))`, `Value(STRING, "6204")`, списки — `Value(ListType(item_t), (item_1, item_2))`.
* Объект предметной области: `CustomValue(ObjectId("order-1"), supply_order_t, values={...}, links={"customer": [ObjectId("company-1")]})`. Сравнение и хэширование по `(self.id, self.type.id)`.

### 4.2. Контекст выполнения в `ProcessEngine`

```python
_objects: dict[ObjectId, CustomValue]
_users: dict[str, User]
_templates: dict[str, ProcessTemplate]        # ключ = target_class.id
_instances: dict[ObjectId, ProcessInstance]   # ключ = object.id

```

`WorkflowSession` создаёт команды и передаёт их в `ProcessService.execute(command)`. Сервис владеет одним `ProcessEngine` и передаёт его в `command.execute(receiver)`. Движок применяет успешный переход сразу и возвращает `OperationResult` с видом операции, идентификаторами, причиной и состояниями до и после.

Общий интерфейс `OperationResult` реализуют `AcceptedResult`, `RejectedResult` и `ErrorResult`. Движок преобразует исключения обработки в результаты. Сервис записывает их со статусами `accepted`, `rejected` и `error` соответственно.

Все параметры конструктора `ProcessService` обязательны и передаются по имени. `objects`, `users` и `templates` берутся из `ParsedConfig`, а `evaluator` и `logger` передаются как зависимости. Сервис формирует `LogEntry` из результата операции, записывает его через `AuditLog` и возвращает сессии. При сбое журнала сервис передаёт ошибку вызывающему коду, а выполненный переход сохраняется.

Каждая команда возвращает наследника `Result`. Запросы передают свои результаты клиенту без записи в аудит. `CanStartResult` содержит разрешение на старт и причину отказа, `ListActionsResult` содержит предпросмотр действий. `ListInstancesCommand` возвращает `ListInstancesResult` со снимком всех экземпляров. Нужный экземпляр клиент находит через `result.instances.get(object_id)`.

`ProcessTemplate` при создании индексирует пользовательские переходы по паре из состояния и действия. Движок получает кандидатов через `transitions_for(state_id, action_id)` и проверяет их условия в порядке объявления.

### 4.3. Условия переходов

Парсер собирает дерево `Expression` при загрузке шаблона. Каждая группа ДНФ становится узлом `And`, группы объединяет `Or`, отрицание одного предиката выражает `Not`. Переход без условия получает `Always()`. Движок и предпросмотр действий передают дерево и текущий объект в `ConditionEvaluator.evaluate(condition, obj, processes)`.

- `ClassPredicate` проверяет принадлежность классу с учётом наследования.
- `ParameterPredicate` применяет `Filled`, `SatisfiesConstraints` или `Comparison` к параметру объекта. Для отсутствующего значения результат равен `False`. Пустая строка и ноль считаются заданными. При сравнении одиночной ссылки используется идентификатор объекта, при сравнении состава — количество элементов.
- Путь может включать одиночные ссылки и один обход списка, например `main_item.items.animal.weight`. `CollectionPredicate` вычисляет вложенное выражение для каждого объекта состава. `SatisfiesConstraints` берёт ограничения конечного параметра из фактического класса его владельца. Для пути, который заканчивается на самой ссылке, проверяются ограничения параметра-ссылки.
- Если путь заканчивается списком и агрегатор ещё не применён, операторы сравнения проверяют каждый элемент списка. Например, `path: numbers`, `operator: ">"`, `value: 2` и `aggregate: all` означают, что каждое число больше двух.
- Парсер выбирает функции по полям `aggregate` и `operator` из `ConditionConfig` и связывает их с узлами при загрузке. Агрегатор получает генератор результатов. Элементы проверяются по мере чтения, поэтому `all` и `any` останавливаются, как только определён результат. Для пустого состава `all` возвращает `True`, а `any` возвращает `False`. `filled` и `satisfies_constraints` доступны как встроенные проверки.
- `ProcessPredicate` ищет экземпляры по направленной связи текущего объекта. Отсутствующая или пустая связь даёт ложь до отрицания. Для каждого адресата отсутствие процесса или проверяемого решения даёт ложь даже при сравнении на неравенство. Агрегатор получает результаты по адресатам в порядке конфигурации.

При запуске из Python можно зарегистрировать функции и использовать в YAML их имена `exactly_one` и `multiple_of`.

```python
from fsm_workflow_engine import ConditionEvaluator, WorkflowSession

evaluator = ConditionEvaluator(
    aggregators={"exactly_one": lambda results: sum(results) == 1},
    operators={"multiple_of": lambda value, divisor: value % divisor == 0},
)
session = WorkflowSession.from_yaml("configs/sample_config.yaml", evaluator=evaluator)
```

---

## 5. Журнал аудита (`audit/audit.py`) и сериализация JSONL

* `AuditLog` (протокол с методом `record(entry: LogEntry) -> None`), реализации:
* `MemoryLog` — хранит `entries: list[LogEntry]` в памяти (для тестов);
* `JsonLinesLog(path)` — дописывает по одной JSON-строке на запись (`ensure_ascii=False`).


* При сериализации `LogEntry` в JSONL:
* `MappingProxyType` преобразуется в обычный `dict`;
* `Decimal` преобразуется в `str` (без потери точности);
* поля `state_before` и `state_after` при отклонении команды без смены состояния заполняются текущим состоянием (никогда не остаются пустыми для запущенного процесса).



---

## 6. Взаимодействие заказа и заказчика

В конфигурации `configs/interacting_orders.yaml` заказ находит заказчика по связи `customer`, фирма находит заказы по собственной связи `orders`. Менеджер подтверждает заказ с допустимой суммой, когда фирма находится в состоянии `verified` и её последнее успешное пользовательское действие — `approve`. После повторной проверки требуется новая команда менеджера.

```mermaid
flowchart LR
    subgraph company["Заказчик"]
        checking -->|approve| verified
        verified -->|revise| checking
    end
    subgraph order["Заказ"]
        preparing -->|submit| ready
        ready -->|confirm| done
        ready -->|return| preparing
        ready -->|customer_changed| preparing
    end
    company -. "customer_changed по связи orders" .-> order
    order -. "проверка state и last_action по связи customer" .-> company
```

```mermaid
classDiagram
    ProcessService --> ProcessEngine : передаёт команде
    ProcessService --> _DeliverEventCommand : доставляет по FIFO
    _DeliverEventCommand --> ProcessEvent
    ProcessEngine --> ProcessTemplate : кандидаты по триггеру
    ProcessTemplate --> Transition
    Transition --> EmitRule
    ProcessEngine --> ConditionEvaluator
    ProcessPredicate --|> Expression
    ProcessPredicate ..> ProcessInstance : state и last_action
    OperationResult --> ProcessEvent : порождённые сообщения
    ProcessService --> AuditLog : команды и доставки
```

Движок выбирает переход по исходному состоянию, виду и имени триггера. Для события он также проверяет, указан ли отправитель в `source_link` самого получателя. Условие вычисляется на объекте получателя. Валидация всех `emit[].to_link` предшествует изменению состояния. Неизвестный ID объекта в конфигурации является ошибкой загрузки. Известный объект с незапущенным процессом получает отдельный отказ при доставке.

Сервис обрабатывает очередь в памяти под блокировкой до возврата исходной команды. Каждая доставка получает запись с `event_name`, `source_object`, `object_id` и `caused_by`. Дочерние сообщения добавляются в конец очереди. При отказе или ошибке получателя источник сохраняет выполненный переход, а сервис продолжает обход очереди.

Сценарии приёмки и автоматические проверки находятся в `tests/test_interactions.py`. Инструкция демонстрации приведена в README.

### Проверка на двух экземплярах

| Исходное состояние | Шаг | Результат локального запуска |
|---|---|---|
| Заказ готовится, фирма на проверке | Менеджер выполняет `submit` | `rejected`, заказ остаётся в `preparing` |
| Фирма на проверке | Проверяющий выполняет `approve` | Фирма в `verified`, заказ всё ещё в `preparing` |
| Фирма одобрена | Менеджер повторяет `submit` | Заказ в `ready` |
| Заказ в `ready` | Проверяющий выполняет `revise` | Фирма в `checking`, доставка `customer_changed` возвращает заказ в `preparing` |
| Заказ возвращён | `approve`, затем `submit` и `confirm` | Заказ в конечном состоянии `done` |

На снимке экрана видны запись команды `revise` и следующая за ней доставка. Поле `caused_by` доставки содержит идентификатор команды. Проверки нескольких адресатов дополнительно подтверждают, что ошибка первой доставки сохраняет состояние источника и позволяет обработать следующего получателя.

![Журнал команды и возврата заказа по событию](customer-revised.svg)
