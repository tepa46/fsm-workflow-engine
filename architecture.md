# Архитектура и контракт (Сервис FSM + 3-1-1 + задел под 3-1-2)

**Стек:** Python 3.10+ (рекомендуется 3.12+) + PyYAML + JSONL  
**Вариант 3:** Управление заказом на поставку стандартной продукции (`supply_order`)  
**Объектная модель:** Паттерн **Type Object** (`Type[T]`, `CustomType`, `Value[T]`, `CustomValue`), наследование (`parent`, полная замена переопределённого `Parameter`) и составность (`ListType`, пути и агрегаторы `all` / `any`).  
**Источник истины по структурам данных:** `models.py` (все модели конфигурации, значений, шаблонов, сообщений и лога иммутабельны — `@dataclass(frozen=True)`; единственный изменяемый объект рантайма — `ProcessInstance`).

---

## 1. Разделение задач и карта модулей

| Сторона | Модули | Классы / сущности (основа UML) | Ответственность |
|---|---|---|---|
| **Доменная модель** | `models.py` *(готово)* | `Type`, `GroundType`, `ListType`, `Value`, `CustomValue`, `CustomType`, `Parameter`, `Constraint` (`Min`, `Max`, `MinQuantity`, `MaxQuantity`), `Predicate`, `Literal`, `State`, `Transition`, `ProcessTemplate`, `ProcessInstance`, `ServiceMessage`, `Command`, `LogEntry` | Иммутабельные структуры данных, проверка типов и наследования при сборке, проверка границ ограничений. |
| **Парсер и условия** | `parser.py`, `conditions.py`, `config.yaml` | `ConfigLoader`, `ConditionEvaluator` | Двухпроходная загрузка YAML, конвертация `Decimal(str(raw))`, разрешение `parent` и `default`, вычисление ДНФ и предикатов (`param`, `class`, `process`). |
| **Сервис и движок** | `service.py`, `engine.py`, `audit.py`, `main.py` | `ServiceFSM`, `ProcessEngine`, `AuditLog` (`JsonLinesLog`, `MemoryLog`) | Динамический `ServiceFSM` с FIFO-очередью, хранение экземпляров процессов, проверка ролей, выбор перехода, цикл внутренних событий `emit`, запись в JSONL. |
| **Тесты** | `tests/` | `pytest` | Юнит-тесты `models.py` *(готово)*, юнит-тесты `ServiceFSM` (Этап 1), сквозные тесты 3-1-1 и 3-1-2. |

---

## 2. Схема потоков и слоёв

```mermaid
flowchart LR
    YAML["config.yaml\n(классы, объекты + links,\nпользователи, процессы)"]
    MSG["Входящие сообщения\nServiceMessage(event, payload)"]

    subgraph Parser["Парсер и условия"]
        CL["ConfigLoader\n(parser.py)"]
        CE["ConditionEvaluator\n(conditions.py)"]
    end

    subgraph Runtime["Сервис и движок"]
        Q_EXT[("Внешняя FIFO-очередь\nServiceFSM")]
        SFSM["ServiceFSM (service.py)\nstates, transitions, handlers"]
        PE["ProcessEngine (engine.py)\nэкземпляры, роли, переходы"]
        Q_INT[("Внутренняя FIFO-очередь\nсобытий emit (3-1-2)")]
        Q_EXT --> SFSM --> PE
        PE <--> Q_INT
    end

    AL["AuditLog (audit.py)\nJsonLinesLog / MemoryLog"]

    YAML --> CL
    CL -->|"CustomType, CustomValue,\nUser, ProcessTemplate"| PE
    CE -->|"evaluate(dnf, obj, ctx)"| PE
    MSG -->|"enqueue(msg)"| Q_EXT
    PE -->|"результат обработки"| SFSM
    SFSM -->|"LogEntry -> JSONL"| AL

```

---

## 3. Этап 1: Динамический сервис `ServiceFSM` (`service.py`) и `AuditLog` (`audit.py`)

Самостоятельный сервис с FIFO-очередью (`collections.deque`) и настраиваемым в рантайме конечным автоматом (не зависит от предметной области 3-1-1).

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

## 4. Контракт между парсером и движком (`models.py`)

### 4.1. Типы и значения

* Примитивы: `INTEGER`, `DECIMAL`, `STRING`, списки: `ListType(element_type)`.
* Пользовательский класс: `CustomType(id, title, parameters, parent=...)`. Сравнение и хэширование по `(type(self), self.id)`.
* Значения: `Value(INTEGER, 10)`, `Value(DECIMAL, Decimal("15000.00"))`, `Value(STRING, "6204")`, списки — `Value(ListType(item_t), (item_1, item_2))`.
* Объект предметной области: `CustomValue(ObjectId("order-1"), supply_order_t, values={...}, links={"customer": [ObjectId("company-1")]})`. Сравнение и хэширование по `(self.id, self.type.id)`.

### 4.2. Контекст выполнения в `ProcessEngine`

```python
classes: dict[str, CustomType]
objects: dict[ObjectId, CustomValue]
roles: dict[str, Role]
users: dict[str, User]
templates: dict[str, ProcessTemplate]        # ключ = target_class.id
instances: dict[ObjectId, ProcessInstance]   # ключ = object.id

```

В 3-1-1 приёмщик передаёт разобранный `Command` методу `ProcessEngine.execute(command)` и получает `LogEntry`.
Для конструктора движка достаточно `config.objects`, `config.users` и `config.templates` из `ParsedConfig`.
Приёмщик может записать возвращённый результат сам или передать движку журнал через `audit=JsonLinesLog(path)`, чтобы результат записывался внутри `execute`.

### 4.3. Условия ДНФ и вычисление предикатов (`conditions.py`)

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

## 5. Журнал аудита (`audit.py`) и сериализация JSONL

* `AuditLog` (абстрактный базовый класс с методом `record(entry: LogEntry) -> None`), реализации:
* `MemoryLog` — хранит `entries: list[LogEntry]` в памяти (для тестов);
* `JsonLinesLog(path)` — дописывает по одной JSON-строке на запись (`ensure_ascii=False`).


* При сериализации `LogEntry` в JSONL:
* `MappingProxyType` преобразуется в обычный `dict`;
* `Decimal` преобразуется в `str` (без потери точности);
* поля `state_before` и `state_after` при отклонении команды без смены состояния заполняются текущим состоянием (никогда не остаются пустыми для запущенного процесса).



---

## 6. Порядок реализации по этапам

1. **Этап 1 (текущий):** `audit.py` + `service.py` + `tests/test_service.py` (динамический `ServiceFSM`, FIFO-очередь, состояния, предикаты, хэндлеры, защита от неоднозначности и исключений, JSONL-лог).
2. **Этап 2 (задание 3-1-1):** `conditions.py` + `parser.py` + `engine.py` + конфиг варианта 3 (`supply_order`) + интеграционные тесты.
3. **Этап 3 (задание 3-1-2):** внутренний FIFO-цикл `emit` в `ProcessEngine`, события `on_event` / `source_link`, предикаты `kind="process"`, трассировка `caused_by` в `LogEntry`.
