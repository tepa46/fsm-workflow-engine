# Архитектура и контракт (3-1-1, 3-1-2 и 3-2)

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
| **Процессы** | `domain/processes/` | `Role`, `User`, `State`, `Transition`, `ProcessTemplate`, `ProcessInstance`, `ProcessEvent` | Шаблоны, переходы, состояние экземпляров, события и права участников процессов. |
| **Условия** | `domain/conditions/`, `evaluation/` | `Expression`, предикаты, `Comparison`, `ConditionConfig`, `ConditionEvaluator` | Выражения определены в домене. Пакет `evaluation` содержит реестр функций и вычислитель условий для движка. |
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

## 3. События процессов

`EmitRule` в переходе задаёт имя события и связь с получателями. При выполнении перехода движок формирует по одному `ProcessEvent` на получателя. Модель в `domain/processes/event.py` хранит имя события и идентификаторы источника и получателя.

`ProcessService.execute(command)` принимает команду или запрос. Порождённые движком события сервис доставляет через внутреннюю FIFO-очередь. Порядок доставки и записи аудита описан в разделе 6.

---

## 4. Контракт между парсером и движком

### 4.1. Типы и значения

Диаграмма классов `domain/objects` доступна в [SVG](diagrams/domain/objects.svg) и в [исходнике Mermaid](diagrams/domain/objects.mmd).

* В пакете `domain/objects/` модуль `types.py` определяет типы и их совместимость, а `parameter.py` — модель параметра. Реализации `Value` в `values.py` проверяют содержимое при создании. `constraints.py` содержит ограничения параметров.
* Примитивы: `INTEGER`, `DECIMAL`, `STRING`, списки: `ListType(element_type)`.
* Пользовательский класс: `CustomType(id, title, parameters, parent=...)`. Пользовательские классы с одинаковым идентификатором равны и имеют одинаковый хэш.
* `Value` — абстрактный класс значений. Примитивы создаются с явным типом, например `GroundValue(10, ground_type=INTEGER)`. Списки принимают кортеж значений и обязательный тип элементов, например `ListValue((item_1, item_2), element_type=item_t)` или `ListValue((), element_type=item_t)`.
* Объект предметной области: `CustomValue(ObjectId("order-1"), supply_order_t, values={...}, links={"customer": [ObjectId("company-1")]})`. Реестр объектов и связи используют `ObjectId`.

### 4.2. Контекст выполнения в `ProcessEngine`

Диаграмма классов `domain/processes` доступна в [SVG](diagrams/domain/processes.svg) и в [исходнике Mermaid](diagrams/domain/processes.mmd).

Диаграмма классов команд и результатов доступна в [SVG](diagrams/engine-commands.svg) и в [исходнике Mermaid](diagrams/engine-commands.mmd).

Последовательность исполнения действия, проверки условия и доставки событий показана на [диаграмме SVG](diagrams/engine-runtime.svg). [Исходник Mermaid](diagrams/engine-runtime.mmd).

```python
_objects: dict[ObjectId, CustomValue]
_users: dict[str, User]
_templates: dict[str, ProcessTemplate]        # ключ = target_class.id
_instances: dict[ObjectId, ProcessInstance]   # ключ = object.id

```

`WorkflowSession` создаёт команды и передаёт их в `ProcessService.execute(command)`. Сервис владеет одним `ProcessEngine` и передаёт его в `command.execute(receiver)`. Движок применяет успешный переход сразу и возвращает `OperationResult` с видом операции, идентификаторами, причиной и состояниями до и после.

Общий интерфейс `OperationResult` реализуют `AcceptedResult`, `RejectedResult` и `ErrorResult`. Движок преобразует исключения обработки в результаты. Сервис записывает их со статусами `accepted`, `rejected` и `error` соответственно. У отказа и ошибки обязательна причина. Исходящие события принадлежат успешному результату.

Все параметры конструктора `ProcessService` обязательны и передаются по имени. `objects`, `users` и `templates` берутся из `ParsedConfig`, а `evaluator` и `logger` передаются как зависимости. Сервис формирует `LogEntry` из результата операции, записывает его через `AuditLog` и возвращает сессии. При сбое журнала сервис передаёт ошибку вызывающему коду, а выполненный переход сохраняется.

Каждая команда возвращает наследника `Result`. Запросы передают свои результаты клиенту без записи в аудит. `CanStartResult` содержит разрешение на старт и причину отказа, `ListActionsResult` содержит предпросмотр действий. Поле `allowed_by_role` отражает совпадение ролей пользователя с ролями состояния, а `executable` — итоговую доступность действия. `ListInstancesCommand` возвращает `ListInstancesResult` со снимком всех экземпляров. Нужный экземпляр клиент находит через `result.instances.get(object_id)`.

`ProcessTemplate` при создании индексирует пользовательские переходы по паре из состояния и действия. Движок получает кандидатов через `transitions_for(state_id, action_id)` и проверяет их условия в порядке объявления.

### 4.3. Условия переходов

Диаграмма классов `domain/conditions` доступна в [SVG](diagrams/domain/conditions.svg) и в [исходнике Mermaid](diagrams/domain/conditions.mmd).

Парсер собирает дерево `Expression` при загрузке шаблона. Каждая группа ДНФ становится узлом `And`, группы объединяет `Or`, отрицание одного предиката выражает `Not`. Переход без условия получает `Always()`. Движок и предпросмотр действий передают дерево и текущий объект в `ConditionEvaluator.evaluate(condition, obj, processes)`.

- `ClassPredicate` проверяет принадлежность классу с учётом наследования.
- `FilledPredicate`, `SatisfiesConstraints` и `ComparisonPredicate` читают параметр объекта и возвращают `False` для отсутствующего значения. Пустая строка и ноль считаются заданными. `ComparisonPredicate` и `CollectionValuePredicate` используют `Comparison.matches(value)`. Для одиночной ссылки сравнивается идентификатор объекта, для состава — количество элементов.
- Путь может включать одиночные ссылки и один обход списка, например `main_item.items.animal.weight`. `CollectionPredicate` вычисляет вложенное выражение для каждого объекта состава. `SatisfiesConstraints` берёт ограничения конечного параметра из фактического класса его владельца. Для пути, который заканчивается на самой ссылке, проверяются ограничения параметра-ссылки.
- Если путь заканчивается списком и агрегатор ещё не применён, операторы сравнения проверяют каждый элемент списка. Например, `path: numbers`, `operator: ">"`, `value: 2` и `aggregate: all` означают, что каждое число больше двух.
- Парсер выбирает функции по полям `aggregate` и `operator` из `ConditionConfig` и связывает их с узлами при загрузке. В предикатах параметров правый операнд сравнения хранится как `GroundValue` со строкой, целым числом или `Decimal`. Любой оператор получает два `Value`. Правила сравнения списков по длине и ссылок по идентификатору применяют встроенные операторы. Агрегатор получает генератор результатов. Элементы проверяются по мере чтения, поэтому `all` и `any` останавливаются, как только определён результат. Для пустого состава `all` возвращает `True`, а `any` возвращает `False`. `filled` и `satisfies_constraints` доступны как встроенные проверки.
- `ProcessPredicate` ищет экземпляры по направленной связи текущего объекта. Отсутствующая или пустая связь даёт ложь до отрицания. Для каждого адресата отсутствие процесса или проверяемого решения даёт ложь даже при сравнении на неравенство. Агрегатор получает результаты по адресатам в порядке конфигурации.

При запуске из Python можно зарегистрировать функции и использовать в YAML их имена `exactly_one` и `multiple_of`.

```python
from fsm_workflow_engine import ConditionEvaluator, WorkflowSession

evaluator = ConditionEvaluator(
    aggregators={"exactly_one": lambda results: sum(results) == 1},
    operators={"multiple_of": lambda value, divisor: value.value % divisor.value == 0},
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

В конфигурации `configs/3-1-2/interacting_orders.yaml` заказ находит заказчика по связи `customer`, фирма находит заказы по собственной связи `orders`. Менеджер подтверждает заказ с допустимой суммой, когда фирма находится в состоянии `verified` и её последнее успешное пользовательское действие — `approve`. После повторной проверки требуется новая команда менеджера.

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
    AcceptedResult --|> OperationResult
    AcceptedResult --> ProcessEvent : порождённые сообщения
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

## 7. Обновление параметров в 3-2

`UpdateParameterCommand` принимает ID пользователя, объекта и параметра, а также
новое скалярное значение. Для запущенного процесса действуют роли текущего
состояния, для ещё не запущенного — роли запуска, если у класса есть шаблон.
Объект без шаблона может обновить известный сессии пользователь. Команда не
выполняет переход и не меняет `last_action`.

Движок проверяет тип значения, но не запрещает замер вне допуска. Допуски
проверяются условиями переходов, поэтому в журнал можно записать плохой замер и
показать, что приёмка с ним отклоняется. Например, обновление погрешности датчика
ДК-18 с `6.4` до `1.1` меняет результат повторной калибровки и приёмки аппарата.

Runtime хранит неизменяемые снимки объектов. Команда заменяет снимок с тем же
`ObjectId`, обновляет вложенные ссылки на него и привязки запущенных процессов.
Поэтому карточка датчика, его собственные условия и условия аппарата читают одно
текущее значение. Исходный `ParsedConfig` не меняется, и `reset` восстанавливает
начальные значения. Команда не меняет состав оборудования и связи по ID.

Успешное изменение записывается в `parameter_changes` с полями `before` и `after`.
Десятичные значения сериализуются строками, чтобы сохранить точность.
Действие процесса может отдельно передать строковые `metadata` для аудита. Они
не влияют на условия переходов. Запуск демо и срез показанных записей описаны
в [README](../README.md#демо-3-2-вариант-1--то-аппаратов-ивл).
