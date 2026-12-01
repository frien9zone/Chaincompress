# Реалізація смартконтрактів ChainCompress

Етап 3, гілка `lab2-blockchain`. Контракти реєструють версії моделей і перевірені метадані файлів, ведуть історію аудиту та розподіляють заблоковану оплату за умовами угоди. Базові сигнатури й назви подій узято з таблиці 6.2. [Звіт ЛР № 1](<../../labs/LR1_ChainCompress (2).docx>), [таблиця архітектурних змін](architecture-changes.md).

## Контракти і дані

| Контракт | Призначення | Дані |
| --- | --- | --- |
| [ModelAudit](../../contracts/ModelAudit.sol) | Реєструє версії, керує їхньою активністю та публікує результати аудиту. | `modelId` типу `bytes32` є ключем `ModelVersion`. Версія містить `bytes32 artifactHash` і `bool active`. Хеш артефакту фіксується при реєстрації. Історію аудиту зберігають події `QualityAudited`. |
| [FileRegistry](../../contracts/FileRegistry.sol) | Приймає перевірені оракулом метадані та передає аудити до `ModelAudit`. | `FileInput` і `FileRecord` мають однакові поля й порядок. `fileId` дорівнює `requestId`. Запис створюється один раз. |
| [StorageDeal](../../contracts/StorageDeal.sol) | Резервує оплату, веде автомат угоди та зараховує кошти до виведення. | `Deal` містить `uint256 dealId`, адреси `owner` і `provider`, `bytes32 fileId`, `uint128 rate`, `uint256 amount`, `uint64 term`, `uint64 acceptBy`, `uint64 endsAt` і `Status status`. Окреме відображення `credits` веде доступні до виведення суми у wei. |

`FileInput` і `FileRecord` використовують такий порядок полів в ABI.

| Позиція | Тип | Поля |
| --- | --- | --- |
| 1–5 | `bytes32`, `address`, `bytes32`, `bytes32`, `string` | `requestId`, `owner`, `originalHash`, `compressedHash`, `cid` |
| 6–9 | `uint64`, `uint8`, `uint8`, `bytes32` | `sizeBytes`, `codec`, `quality`, `modelId` |
| 10–12 | `uint16`, `uint16`, `uint16` | `minSsim`, `actualSsim`, `predictedSsim` |
| 13–14 | `uint64`, `bytes32` | `predictedSizeBytes`, `modelInputHash` |

На етапі 7 внутрішнє зберігання переведено на `StoredFile` і `StoredDeal`. `getFile` та `getDeal` беруть ідентифікатори з ключів mapping і відтворюють кортежі в наведеному зовнішньому форматі. Нова розкладка слотів призначена для свіжих розгортань. [Вимірювання та розкладка](gas-analysis.md).

Коди `codec` — JPEG `0`, WebP `1`, AVIF `2`. Допустима якість — `55`, `70`, `85`, `95`. Розміри додатні, SSIM належить діапазону від `0` до `10_000`. Майбутній оракул перетворює фактичну оцінку через `floor(ssim × 10_000)` після перевірки діапазону. Реєстрація вимагає `actualSsim >= minSsim`, активну модель, коректні ідентифікатори й хеші та адресу власника. Значення прогнозу зберігаються як окрема частина запису.

Для CID підтримуються CIDv0 у base58btc з multihash SHA2-256 та CIDv1 у нижньому регістрі base32 без доповнення з кодеком `dag-pb` або `raw` і 32-байтовим SHA2-256. Перевірки форми обмежені 46 або 59 символами. Контрольні відбитки `originalHash` і `compressedHash` є SHA-256 відповідних сирих байтів файлу. Байти зображень та матеріали аудиту залишаються поза ланцюгом. [Специфікація CID](https://specs.ipfs.tech/cid/), [пояснення зв’язку CID і хешів файлів](https://docs.ipfs.tech/concepts/content-addressing/#cids-are-not-file-hashes).

## Канонічний вхід моделі

`modelInputHash` — SHA-256 послідовності з префікса ASCII `ChainCompress/model-input/v1` і байта `00`, п’яти значень IEEE 754 binary64 у порядку big-endian та двох байтів `codec` і `quality`. Порядок ознак з ноутбука — `luma_mean`, `luma_std`, `luma_entropy`, `edge_strength`, `rgb_range_mean`. Використовуються значення до кодування, які одержує регресор. `NaN` та нескінченність відхиляються під час підготовки даних, а `-0.0` кодується як `+0.0`. Пара параметрів відповідає варіанту, до якого належать зафіксовані прогнози. Вхідний відбиток охоплює лише ознаки й параметри прогнозу. Поріг приймання і версія моделі зберігаються окремими полями запису.

Контрольний вектор використано в тесті реєстру. Його можна відтворити в Python.

```python
from hashlib import sha256
from struct import pack

payload = b"ChainCompress/model-input/v1\x00" + pack(">5dBB", 128.0, 12.5, 5.75, 2.0, 18.0, 1, 85)
assert sha256(payload).hexdigest() == "3d094705b74880df183a573a274b43a2ec514d4d692cf707596e1595577aa18b"
```

## Функції, доступ, події та помилки

Виклики з браком ролі повертають `AccessControlUnauthorizedAccount(account, role)`. Стандартні функції `AccessControl` керують іншими ролями й повертають `RoleGranted` та `RoleRevoked` при зміні. `renounceRole` перевіряє адресу підтвердження та повертає `AccessControlBadConfirmation()` у разі помилки. Помилки нових перевірок нижче мають власні селектори.

| ModelAudit | Доступ | Результат або подія | Помилки |
| --- | --- | --- | --- |
| `registerModel(bytes32 modelId, bytes32 artifactHash)` | `DEFAULT_ADMIN_ROLE` | Нова активна версія, `ModelRegistered(modelId, artifactHash)` | `ModelExists`, `InvalidInput` |
| `setActive(bytes32 modelId, bool active)` | `DEFAULT_ADMIN_ROLE` | `ModelStatusChanged(modelId, active)` | `UnknownModel` |
| `isActive(bytes32 modelId) → bool` | Публічне читання | `false` для невідомої або неактивної версії | — |
| `getModel(bytes32 modelId) → ModelVersion` | Публічне читання | Запис версії | `UnknownModel` |
| `recordAudit(bytes32 fileId, bytes32 modelId, address auditor, uint16 score, bytes32 evidenceHash)` | `REGISTRY_ROLE` | `QualityAudited(fileId, modelId, auditor, score, evidenceHash)` | `UnknownModel`, `InvalidInput` |

| FileRegistry | Доступ | Результат або подія | Помилки |
| --- | --- | --- | --- |
| `registerFile(FileInput input) → bytes32` | `ORACLE_ROLE`, поза паузою | `FileRegistered(fileId, owner, modelId)` | `DuplicateRequest`, `InvalidInput`, `QualityBelowThreshold`, `InactiveModel`, `EnforcedPause` |
| `getFile(bytes32 fileId) → FileRecord` | Публічне читання | Незмінний запис | `UnknownFile` |
| `auditFile(bytes32 fileId, uint16 score, bytes32 evidenceHash)` | `AUDITOR_ROLE` | Виклик `ModelAudit.recordAudit` з оригінальним `modelId` і адресою аудитора | `UnknownFile`, `InvalidInput`. Помилки виклику `ModelAudit` передаються викликачеві. |
| `replaceOracle(address newOracle)` | `DEFAULT_ADMIN_ROLE` | `OracleReplaced(previousOracle, newOracle)` та зміни ролі | `InvalidOracle` |
| `grantRole`, `revokeRole` | Адміністратор відповідної ролі | Події OpenZeppelin | `ManagedOracleRole` для `ORACLE_ROLE` |
| `renounceRole` | Власник ролі | Зміна ролі. Для чинного оракула також `OracleReplaced(previousOracle, address(0))`. | Помилки AccessControl |
| `pause()`, `unpause()` | `DEFAULT_ADMIN_ROLE` | `Paused(account)`, `Unpaused(account)` | `EnforcedPause`, `ExpectedPause` |
| `oracle()`, `modelAudit()` | Публічне читання | Адреси оракула й контракту аудиту | — |

| StorageDeal | Доступ | Результат або подія | Помилки |
| --- | --- | --- | --- |
| `createDeal(bytes32 fileId, address provider, uint128 rate, uint64 term, uint64 acceptBy) → uint256` | Власник файлу, `payable`, поза паузою | `DealCreated(dealId, fileId, provider, amount)` | `UnknownFile` з реєстру, `NotFileOwner`, `InvalidTerms`, `IncorrectPayment`, `EnforcedPause` |
| `acceptDeal(uint256 dealId)` | Призначений провайдер, поза паузою | `DealAccepted(dealId, endsAt)` | `UnknownDeal`, `ForbiddenProvider`, `InvalidState`, `DeadlinePassed`, `EnforcedPause` |
| `settleDeal(uint256 dealId)` | Будь-яка адреса після завершення строку активної угоди | `DealSettled(dealId, amount)` | `UnknownDeal`, `InvalidState`, `TooEarly` |
| `refundExpired(uint256 dealId)` | Будь-яка адреса після дедлайну неприйнятої угоди | `DealRefunded(dealId, amount)` | `UnknownDeal`, `InvalidState`, `TooEarly` |
| `withdraw()` | Отримувач із кредитом | `Withdrawal(account, amount)` | `NoCredit`, `TransferFailed`, `ReentrancyGuardReentrantCall` |
| `getDeal(uint256 dealId) → Deal` | Публічне читання | Умови й стан угоди | `UnknownDeal` |
| `credits(address account)`, `fileRegistry()` | Публічне читання | Сума кредиту й адреса реєстру | — |
| `pause()`, `unpause()` | `DEFAULT_ADMIN_ROLE` | `Paused(account)`, `Unpaused(account)` | `EnforcedPause`, `ExpectedPause` |

`ModelAudit` і `FileRegistry` повертають `InvalidInput` для некоректної початкової конфігурації, `StorageDeal` повертає `InvalidConfiguration`. Реєстр і контракт угод перевіряють, що адреса їхньої залежності вже містить код.

## Взаємодія і порядок розгортання

```mermaid
classDiagram
    class ModelAudit {
        ModelVersion
        registerModel()
        setActive()
        isActive()
        recordAudit()
    }
    class FileRegistry {
        FileInput
        FileRecord
        registerFile()
        getFile()
        auditFile()
        replaceOracle()
        pause()
        unpause()
    }
    class StorageDeal {
        Deal
        createDeal()
        acceptDeal()
        settleDeal()
        refundExpired()
        withdraw()
        pause()
        unpause()
    }
    StorageDeal --> FileRegistry : getFile
    FileRegistry --> ModelAudit : isActive / recordAudit
```

1. Розгорнути `ModelAudit(admin)`.
2. Розгорнути `FileRegistry(modelAudit, admin, initialOracle, initialAuditor)`.
3. Розгорнути `StorageDeal(fileRegistry, admin)`.
4. Від адміністратора викликати `ModelAudit.grantRole(REGISTRY_ROLE, address(fileRegistry))`.
5. Перевірити призначення адміністратора, оракула й аудитора, задані в конструкторах, та версію моделі перед першою реєстрацією файлу.

`registerFile` перевіряє активність версії в `ModelAudit`. Під час аудиту `FileRegistry` передає первісну версію, адресу аудитора, оцінку й відбиток доказу. `recordAudit` приймає відомі деактивовані версії. Історія доступна в подіях контракту аудиту за `fileId`, `modelId` або `auditor`.

## Автомат угоди, оплата і пауза

```mermaid
stateDiagram-v2
    [*] --> Created: createDeal резервує оплату
    Created --> Active: acceptDeal до acceptBy включно
    Active --> Settled: settleDeal від endsAt
    Created --> Refunded: refundExpired після acceptBy
    Settled --> [*]
    Refunded --> [*]
```

Угоди нумеруються з `1`. Кожен перехід спочатку перевіряє існування запису за ненульовою адресою власника. Лише вказаний провайдер приймає `Created` за `block.timestamp <= acceptBy`. Тоді `endsAt = block.timestamp + term`. `settleDeal` з `endsAt` переводить `Active` в `Settled` і зараховує провайдеру кредит. Лише після `acceptBy` неприйнята угода переходить у `Refunded` з кредитом для власника. Обидві операції може викликати стороння адреса, отримувач фіксується умовами угоди.

`amount = uint256(sizeBytes) * uint256(rate)` у wei. Використовується виміряний розмір. Тариф визначено для повного погодженого строку. `msg.value` має дорівнювати сумі, `acceptBy` має бути в майбутньому, а `acceptBy + term` має вміщатися у `uint64`. Після зміни стану на кінцевий повторне зарахування відхиляється. `withdraw` застосовує checks-effects-interactions і `nonReentrant`, обнуляє кредит до зовнішнього виклику та перевіряє успіх переказу. Невдалий переказ відкочує обнулення, що зберігає кредит.

Адміністратор ставить `FileRegistry` і `StorageDeal` на паузу окремо. У реєстрі зупиняється лише реєстрація файлів. У контракті угод зупиняється створення та прийняття, включно з прийняттям раніше створених пропозицій. Це обмежує набуття нових зобов’язань під час інциденту. Дедлайни продовжують діяти. Після спливу `acceptBy` кошти за неприйняту пропозицію можна повернути без зняття паузи. Аудит, розрахунок за активними угодами та виведення кредиту зберігаються у звичайних межах.

## Заміна оракула і межа довіри

`replaceOracle` в одній транзакції відкликає попередню роль, змінює адресу і видає роль новому оракулу. `grantRole` та `revokeRole` для `ORACLE_ROLE` відхиляються. Чинний оракул може сам відмовитися від ролі. Тоді поточна адреса очищається, а адміністратор призначає наступну через `replaceOracle`. Заміна доступна під час паузи. У разі інциденту адміністратор призупиняє реєстрацію, замінює адресу, звіряє події й права та поновлює роботу. Раніше підтверджені записи залишаються доступними для аудиту.

Оракул засвідчує байти, їхні SHA-256, розмір і фактичний SSIM. Контракти перевіряють повноваження, допустимість полів, модель і поріг за отриманими числами. Зв’язок CID з байтами, відповідність відбитка вхідним ознакам, вимір SSIM і доступність файла перевіряються поза ланцюгом. Компрометація оракула до підтвердження паузи або заміни дозволяє подати неправдиві значення, що проходять ці перевірки. Оплата прив’язана до виконання часових умов угоди. Перевірка зберігання провайдером залишається позаланцюговою.

## Первинні перевірки

| Команда | Фактичний результат |
| --- | --- |
| `forge fmt`, `forge fmt --check` | Код `0` для обох команд. |
| `forge build` | Код `0` у профілі користувача. Метадані всіх трьох артефактів підтвердили `0.8.30+commit.73712a01`, EVM Prague і оптимізатор із 200 запусками. |
| `forge test -vv` | 24 пройшли, 0 невдалих, 0 пропущених. Це 23 нові тести та 1 попередній smoke-тест. |
| `forge coverage` | Код `0`, 24 тести пройшли. |
| `forge test --gas-report` | Код `0`, 24 тести пройшли. [Початковий вивід Forge](gas-baseline.txt). |
| `git diff --check`, `git status --short` | Код `0` для обох команд. Зміни залишилися в робочому дереві. |

Тести перевіряють збережені поля й події, правила доступу, статуси та дедлайни з `vm.warp`, баланс escrow, кредити, повторні виклики й невдалий переказ. Наскрізний тест підтверджує аудит деактивованої моделі та доступ до завершення угоди, повернення й виведення під час паузи.

| Область `forge coverage` | Рядки | Гілки |
| --- | ---: | ---: |
| `ModelAudit.sol` | 100,00 % (24/24) | 80,00 % (4/5) |
| `FileRegistry.sol` | 96,10 % (74/77) | 93,75 % (15/16) |
| `StorageDeal.sol` | 100,00 % (54/54) | 92,86 % (13/14) |
| Три виробничі контракти разом | **98,06 % (152/155)** | **91,43 % (32/35)** |
| `Total` з виводу Forge, включно з допоміжними файлами тестів | 98,40 % (184/187) | 91,43 % (32/35) |

Forge автоматично вимкнув оптимізацію для інструментування покриття й вивів попередження про зіставлення окремих вузлів і діапазонів коду. Показники наведено за звітом цієї версії інструмента. `foundry.toml` збережено. Під час повторної збірки в ізольованому процесі не вдалося записати кеш сигнатур. Збірка у профілі користувача пройшла з двома повідомленнями про стиль імен `immutable`-гетерів `modelAudit` і `fileRegistry`. Для повного набору залишаються 35+ тестів, інваріанти та статичний аналіз на окремому етапі.

## Початковий газ

Звіт зібрано тим самим набором тестів із Solidity 0.8.30, EVM Prague, `optimizer_runs = 200` і `via_ir = false`. Показники функцій охоплюють успішні виклики та виклики з `revert`. Для порівняння оптимізацій будуть потрібні однакові вхідні дані та квитанції окремих успішних транзакцій. [Повний вивід `forge test --gas-report`](gas-baseline.txt).

| Розгортання | Газ | Розмір розгортання за Forge, байт |
| --- | ---: | ---: |
| ModelAudit | 537 132 | 2 460 |
| FileRegistry | 1 685 300 | 7 788 |
| StorageDeal | 1 269 494 | 5 850 |

| Контракт і операція | Мінімум | Медіана | Максимум | Виклики |
| --- | ---: | ---: | ---: | ---: |
| ModelAudit.`registerModel` | 24 155 | 70 454 | 70 454 | 27 |
| ModelAudit.`setActive` | 24 196 | 28 043 | 49 955 | 7 |
| ModelAudit.`recordAudit` | 25 430 | 27 662 | 30 216 | 4 |
| FileRegistry.`registerFile` | 33 078 | 43 127 | 308 640 | 44 |
| FileRegistry.`auditFile` | 24 841 | 26 993 | 39 828 | 5 |
| FileRegistry.`replaceOracle` | 24 207 | 26 405 | 58 356 | 5 |
| StorageDeal.`createDeal` | 24 911 | 55 877 | 236 127 | 18 |
| StorageDeal.`acceptDeal` | 23 650 | 30 399 | 35 132 | 9 |
| StorageDeal.`settleDeal` | 23 759 | 26 125 | 57 193 | 7 |
| StorageDeal.`refundExpired` | 23 739 | 26 019 | 55 158 | 6 |
| StorageDeal.`withdraw` | 28 564 | 32 370 | 32 370 | 5 |
