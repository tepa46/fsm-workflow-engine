# Архитектура и контракт (3-1-1 с заделом на 3-1-2)

**Стек:** Python 3.10+ (рекомендуется 3.12+) + PyYAML + JSONL  
**Вариант 3:** Управление заказом на поставку стандартной продукции (`supply_order`)  
**Объектная модель:** Паттерн **Type Object** (`Type[T]`, `CustomType`, `Value[T]`, `CustomValue`), наследование (`parent`, полная замена переопределённого `Parameter`) и составность (`ListType`, пути и агрегаторы `all` / `any`).  
**Модели данных** собраны в пакете `fsm_workflow_engine.models`. Модели конфигурации, значений, шаблонов, сообщений и лога зафиксированы через `@dataclass(frozen=True)`. Текущее состояние и последнее успешное действие хранятся в `ProcessInstance`.

---

## 1. Разделение задач и карта модулей

Пути к модулям указаны относительно `src/fsm_workflow_engine/`.

| Сторона | Модули | Классы / сущности (основа UML) | Ответственность |
|---|---|---|---|
| **Объекты** | `models/objects.py` | `Type`, `GroundType`, `ListType`, `Value`, `CustomValue`, `CustomType`, `Parameter`, `Constraint` (`Min`, `Max`, `MinQuantity`, `MaxQuantity`) | Типы и значения, наследование параметров, состав и ограничения. |
| **Процессы и сообщения** | `models/processes.py`, `models/messages.py` | `Role`, `User`, `Predicate`, `Literal`, `State`, `Transition`, `ProcessTemplate`, `ProcessInstance`, `ServiceMessage`, `LogEntry` | Шаблоны, состояние экземпляров, сообщения сервиса и результаты обработки. |
| **Парсер** | `parser/parser.py` | `load_config_yaml`, `ParsedConfig` | Загрузка YAML, разбор классов, объектов и шаблонов, разрешение ссылок. |
| **Движок** | `engine/process_engine.py`, `engine/conditions.py`, `engine/results.py` | `ProcessEngine`, `ConditionEvaluator`, `OperationResult` | Хранение экземпляров, проверка ролей, вычисление ДНФ, выполнение перехода и возврат результата. |
| **Исполняемые команды** | `engine/commands.py`, `engine/process_service.py` | `Command`, `StartProcessCommand`, `RunActionCommand`, `ProcessService` | Вызов операций движка и запись результата. |
| **Журнал** | `audit/audit.py` | `AuditLog`, `JsonLinesLog`, `MemoryLog` | Запись результатов в JSONL и хранение записей в памяти. |
| **Сервисы** | `services/session.py` | `WorkflowSession` | Управление сессией, создание команд, просмотр объектов и доступных действий. |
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
    PE -->|"evaluate(dnf, obj)"| CE["ConditionEvaluator"]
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

## 4. Контракт между парсером и движком (`models/`)

### 4.1. Типы и значения

* Примитивы: `INTEGER`, `DECIMAL`, `STRING`, списки: `ListType(element_type)`.
* Пользовательский класс: `CustomType(id, title, parameters, parent=...)`. Сравнение и хэширование по `(type(self), self.id)`.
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

### 4.3. Условия ДНФ и вычисление предикатов (`engine/conditions.py`)

* Тип условия в `Transition.condition`: `ConditionDNF = tuple[tuple[Literal, ...], ...]` (внешний `tuple` — `OR`, внутренний `tuple` — `AND`, пустой кортеж `()` — безусловный переход `Always`).
* В 3-1-1 вычислитель получает условие и объект через `ConditionEvaluator.evaluate(dnf, obj)`. Контекст экземпляров потребуется для предикатов связанных процессов в 3-1-2.
* **Предикат параметра (`kind="param"`):**
* Путь `path` обозначает параметр самого объекта (`"total_amount"`) или параметр объекта на один уровень ниже (`"items.quantity"`). Для списка требуется `aggregate`, а для одиночной ссылки используется прямой доступ.
* Если параметр не задан (ключ отсутствует в `obj.value`) → любой предикат возвращает `False`, отрицание `Literal(..., negated=True)` даёт `True`.
* Оператор `filled`: для скаляра `True` при наличии ключа в `obj.value` (`""` и `0` дают `True`); для `ListType` — `len(val.value) > 0`.
* Оператор `in_range`: проверяет `all(c.check(raw_val) for c in param.constraints)`, где `param` берётся из конечного `CustomType` по пути `path`.
* Сравнения (`=`, `!=`, `<`, `<=`, `>`, `>=`): для `ListType` сравнивается `len(val.value)`.
* Агрегаторы по составу: для пустого кортежа `()` агрегатор `all` → `True`, `any` → `False`. Неизвестный агрегатор бросает `ValueError`.


* **Предикат класса (`kind="class"`):** `obj.type.is_a(predicate.target_class)`.
* **Предикат связанного процесса (`kind="process"`, этап 3-1-2):**
* Берёт цели связи `obj.links.get(predicate.link, ())`.
* Если связь отсутствует или пуста → возвращает **`False` даже при `aggregate="all"**`.
* Если у целевого объекта не запущен `ProcessInstance` или проверяется `last_action is None` → возвращает `False` (даже для `!=`).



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

- `models/` уже описывает направленные связи в `CustomValue.links`, последнее действие в `ProcessInstance.last_action` и правила событий в `Transition`. Внутреннее событие можно описать в `models/messages.py` отдельной моделью с идентификаторами источника, получателя и породившей записи.
- `ConditionEvaluator` сможет получать доступ на чтение к состояниям и последним действиям связанных экземпляров. Один и тот же способ вычисления условия понадобится для выполнения перехода и для просмотра доступных действий в `WorkflowSession`.
- `ProcessEngine` сможет ставить события в очередь после успешного перехода и доставлять их в порядке создания до следующей внешней команды. Каждая доставка получит собственную запись с `caused_by`; отказ получателя сохраняет успешный переход источника.
