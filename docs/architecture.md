# Архитектура и контракт (3-1-1 с заделом на 3-1-2)

**Стек:** Python 3.10+ (рекомендуется 3.12+) + PyYAML + JSONL  
**Вариант 3:** Управление заказом на поставку стандартной продукции (`supply_order`)  
**Объектная модель:** Паттерн **Type Object** (`Type`, `CustomType`, `Value`, `CustomValue`), наследование (`parent`, полная замена переопределённого `Parameter`) и составность (`ListType`, пути и агрегаторы `all` / `any`).

**Доменные модели** определены в `objects/`, `evaluation/` и `engine/`. Записи журнала определены в `audit/`. Модели конфигурации, значений, шаблонов, сообщений и лога зафиксированы через `@dataclass(frozen=True)`. Текущее состояние и последнее успешное действие хранятся в `ProcessInstance`.

---

## 1. Разделение задач и карта модулей

Пути к модулям указаны относительно `src/fsm_workflow_engine/`.

| Сторона | Модули | Классы / сущности (основа UML) | Ответственность |
|---|---|---|---|
| **Объекты** | `objects/` | `Type`, `GroundType`, `ListType`, `Value`, `CustomValue`, `CustomType`, `Parameter`, `Constraint` (`Min`, `Max`, `MinQuantity`, `MaxQuantity`) | Типы и значения, наследование параметров, состав и ограничения. |
| **Процессы** | `engine/processes.py` | `Role`, `User`, `State`, `Transition`, `ProcessTemplate`, `ProcessInstance` | Шаблоны, описание переходов и состояние экземпляров. |
| **Условия** | `evaluation/` | `Expression`, предикаты, `ValueCheck`, `ConditionConfig`, `ConditionEvaluator` | Вычисление логических выражений, настройка операторов и агрегаторов. |
| **Парсер** | `parser/parser.py` | `load_config_yaml`, `ParsedConfig` | Загрузка YAML, разбор классов, объектов и шаблонов, разрешение ссылок. |
| **Движок** | `engine/process_engine.py`, `engine/results.py` | `ProcessEngine`, `OperationResult` | Хранение экземпляров, проверка ролей, выполнение перехода и возврат результата. |
| **Исполняемые команды** | `engine/commands.py`, `engine/process_service.py` | `Command`, `StartProcessCommand`, `RunActionCommand`, `ProcessService` | Вызов операций движка и запись результата. |
| **Журнал** | `audit/audit.py` | `LogEntry`, `AuditLog`, `JsonLinesLog`, `MemoryLog` | Запись результатов в JSONL и хранение записей в памяти. |
| **Сервисы** | `services/session.py`, `objects/messages.py` | `WorkflowSession`, `ServiceMessage` | Управление сессией, создание команд, просмотр доступных действий и модель сообщения для чернового контракта. |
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
    WS -->|"set_command(command) / execute_command()"| PS["ProcessService"]
    PS -->|"execute()"| CMD["Command"]
    CMD -->|"start() / act()"| PE["ProcessEngine"]
    PE -->|"evaluate(condition, obj)"| CE["ConditionEvaluator"]
    PE -->|"OperationResult"| CMD
    CMD -->|"OperationResult"| PS
    PS -->|"LogEntry"| AL["AuditLog"]
    PS -->|"LogEntry"| WS
```

---

## 3. Черновой контракт отдельного сервиса `ServiceFSM`

Эскиз самостоятельного сервиса с FIFO-очередью (`collections.deque`) и настраиваемым в рантайме конечным автоматом. В текущей реализации команды вызывают `ProcessEngine.start()` и `ProcessEngine.act()`.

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

* В пакете `objects/` модуль `types.py` определяет типы и объявления параметров. `values.py` содержит значения, экземпляры пользовательских классов и `ObjectId`. `constraints.py` содержит ограничения параметров.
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

`WorkflowSession` создаёт `StartProcessCommand` или `RunActionCommand` с привязанным движком, устанавливает её через `ProcessService.set_command(command)` и вызывает `execute_command()`. Команда вызывает `ProcessEngine.start()` или `act()`. Движок применяет успешный переход сразу и возвращает `OperationResult` с видом операции, идентификаторами, статусом, причиной и состояниями до и после. Команда возвращает этот результат сервису.

Общий интерфейс `OperationResult` реализуют `AcceptedResult`, `RejectedResult` и `ErrorResult`. Движок преобразует исключения обработки в результаты. Сервис записывает их со статусами `accepted`, `rejected` и `error` соответственно.

Все параметры конструктора движка обязательны и передаются по имени. `objects`, `users` и `templates` берутся из `ParsedConfig`, а `evaluator` передаётся как зависимость. `ProcessService` вызывает `command.execute()`, формирует `LogEntry` из результата команды и записывает его через `AuditLog`. Сервис возвращает запись сессии после успешной записи. При сбое журнала сервис передаёт ошибку вызывающему коду, а выполненный переход сохраняется.

`ProcessTemplate` при создании индексирует пользовательские переходы по паре из состояния и действия. Движок получает кандидатов через `transitions_for(state_id, action_id)` и проверяет их условия в порядке объявления.

### 4.3. Условия переходов

Парсер собирает дерево `Expression` при загрузке шаблона. Каждая группа ДНФ становится узлом `And`, группы объединяет `Or`, отрицание одного предиката выражает `Not`. Переход без условия получает `Always()`. Движок и предпросмотр действий передают дерево и текущий объект в `ConditionEvaluator.evaluate(condition, obj)`.

- `ClassPredicate` проверяет принадлежность классу с учётом наследования.
- `ParameterPredicate` применяет `Filled`, `SatisfiesConstraints` или `Comparison` к параметру объекта. Для отсутствующего значения результат равен `False`. Пустая строка и ноль считаются заданными. При сравнении одиночной ссылки используется идентификатор объекта, при сравнении состава — количество элементов.
- Путь может включать одиночные ссылки и один обход списка, например `main_item.items.animal.weight`. `CollectionPredicate` вычисляет вложенное выражение для каждого объекта состава. `SatisfiesConstraints` берёт ограничения конечного параметра из фактического класса его владельца. Для пути, который заканчивается на самой ссылке, проверяются ограничения параметра-ссылки.
- Если путь заканчивается списком и агрегатор ещё не применён, операторы сравнения проверяют каждый элемент списка. Например, `path: numbers`, `operator: ">"`, `value: 2` и `aggregate: all` означают, что каждое число больше двух.
- Парсер выбирает функции по полям `aggregate` и `operator` из `ConditionConfig` и связывает их с узлами при загрузке. Агрегатор получает генератор результатов. Элементы проверяются по мере чтения, поэтому `all` и `any` останавливаются, как только определён результат. Для пустого состава `all` возвращает `True`, а `any` возвращает `False`. `filled` и `satisfies_constraints` доступны как встроенные проверки.
- `ProcessPredicate` хранит описание проверки связанного процесса для этапа 3-1-2. Попытка его вычислить в движке 3-1-1 даёт ошибку.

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

## 6. Задел на взаимодействующие процессы (3-1-2)

Парсер заполняет поля событий в моделях переходов. Движок в 3-1-1 обрабатывает команды `start` и `action`.

- `CustomValue.links` хранит направленные связи, `ProcessInstance.last_action` — последнее действие, а `Transition` — правила событий. Внутреннее событие можно описать отдельной моделью с идентификаторами источника, получателя и породившей записи.
- `ConditionEvaluator` сможет получать доступ на чтение к состояниям и последним действиям связанных экземпляров. Один и тот же способ вычисления условия понадобится для выполнения перехода и для просмотра доступных действий в `WorkflowSession`.
- `ProcessEngine` сможет ставить события в очередь после успешного перехода и доставлять их в порядке создания до следующей внешней команды. Каждая доставка получит собственную запись с `caused_by`; отказ получателя сохраняет успешный переход источника.
