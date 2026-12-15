# Аналіз безпеки ChainCompress

Лабораторна робота № 2, етап 6 · ХНУРЕ, ПЗПІ-23-9 · 30.11.2026.

## Мета і методика

Перевірено `ModelAudit`, `FileRegistry` та `StorageDeal` статичним аналізом, ручним розбором ролей, переходів стану й зовнішніх викликів, а також повторним запуском тестів. Для кожного зауваження Slither звірено умову спрацьовування з кодом, правилами угод і тестами. Покриття показує виконання ділянок, які врахував Forge. Воно не доводить відсутність уразливостей.

До змін робочої теки зафіксовано стан гілки `lab2-blockchain`, коміт `a9ede1d`, SHA-256 трьох контрактів, `foundry.toml`, ноутбука, трьох DOCX і початкового звіту газу. Початкова команда `forge build` завершилася з кодом `0`. У початковому `forge test -vv` пройшов 61 тест. [Початковий стан](evidence/security/baseline-state.json), [збірка](evidence/security/baseline-build.txt), [тести](evidence/security/baseline-forge-test.txt).

## Інструменти

| Інструмент | Версія або налаштування |
| --- | --- |
| Python та Git Bash | Python 3.12.14, Git Bash 5.3.9 x64 |
| Slither і crytic-compile | `slither-analyzer` 0.11.6, `crytic-compile` 0.4.2, `solc-select` 1.2.0. Точні версії всіх пакетів зафіксовано в `security/requirements.txt`. |
| Forge | 1.3.1, коміт `08d3a4ad4d78b62bcb897350803bf96fc2cf6cc9` |
| Компіляція Slither через Forge | Solidity `0.8.30+commit.73712a01`, Prague, оптимізатор увімкнено з `runs = 200`, `viaIR = false`. Підтверджено метаданими збірки кожного контракту. |
| Solidity-залежності | OpenZeppelin Contracts 5.4.0, forge-std 1.9.7 |

Пакети встановлено з PyPI в окреме `.venv-security`, перевірка `pip check` пройшла. Перший запуск `slither --version` без активації середовища завершився перед аналізом з `WinError 5`: `solc-select` намагався створити каталог у профілі Windows. Після `source .venv-security/Scripts/activate` змінна `VIRTUAL_ENV` спрямувала `solc-select` до цього середовища. Аналіз відпрацював нативно в Git Bash. [Журнал першого запуску](evidence/security/slither-native-startup.txt), [фактичні версії](evidence/security/tool-versions.txt), [Slither 0.11.6](https://github.com/crytic/slither/releases/tag/0.11.6), [crytic-compile 0.4.2](https://github.com/crytic/crytic-compile/releases/tag/0.4.2).

## Область і результат Slither

Slither зібрав Foundry-проєкт через `forge build --build-info` з поточними налаштуваннями та імпортами OpenZeppelin. Виходи компіляції й кеш для цього запуску спрямовано в ігнорований `.security-tmp/`. `--exclude-dependencies` і `--filter-paths` обмежують повідомлення, які стосуються лише залежностей або шляхів `lib`, `tests`, `script`. Імпорти залишилися частиною моделі аналізу. Власні контракти та детектори з набору за замовчуванням залишено в області аналізу. Резюме містить три власні контракти за іменами та сім контрактів і інтерфейсів OpenZeppelin. У журналі запуску зазначено 10 контрактів і 102 детектори. [Текстовий результат](evidence/security/slither-before.txt), [JSON](evidence/security/slither-before.json), [human-summary і contract-summary](evidence/security/slither-summary.txt).

| Impact | High | Medium | Low | Informational | Optimization | Усього |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Кількість повідомлень | 0 | 0 | 4 | 1 | 0 | 5 |

У JSON отримано `success: true`, `error: null` і п’ять записів у `results.detectors`. Код завершення `127` у цій інсталяції Git Bash відповідає `sys.exit(-1)` нативного Python, що підтверджено окремим запуском. За стандартного режиму `pedantic` Slither викликає `sys.exit(-1)` за наявності будь-якого повідомлення. Оскільки той самий виклик використовується і для помилок аналізу, статус розрізнено за JSON та журналом компіляції. Окремий запуск принтерів на вже зібраному build-info завершився з кодом `0` і відтворив підсумок `4 Low + 1 Informational`. [Перевірка коду завершення](evidence/security/slither-exit-status-probe.txt), [реалізація CLI Slither 0.11.6](https://github.com/crytic/slither/blob/0.11.6/slither/__main__.py).

## Розбір усіх зауважень

Порядок рядків у таблиці відповідає масиву `results.detectors` у збереженому JSON. Рівні Impact і Confidence наведено за звітом Slither.

| № | Детектор, Impact / Confidence | Контракт, функція і рядки | Умова та можливий наслідок | Класифікація, рішення й повторна перевірка |
| ---: | --- | --- | --- | --- |
| 1 | `timestamp`, Low / Medium | `StorageDeal.refundExpired`, 134–142, порівняння 137 | Угода в стані `Created` повертає кошти лише за `block.timestamp > acceptBy`. Якщо блок із транзакцією має час рівно `acceptBy`, повернення ще недоступне. | **Допустимий залишковий ризик.** Збережено сувору межу, щоб на `acceptBy` залишалася можливість прийняти угоду. `testRefundsOnlyExpiredUnacceptedDealToOwner` перевірив обидві сторони межі, кредит і повторне повернення. |
| 2 | `timestamp`, Low / Medium | `StorageDeal.settleDeal`, 122–130, порівняння 125 | Нарахування кредиту активної угоди залежить від часу блока, до `endsAt` операція відхиляється. Затримка включення може відкласти нарахування. | **Допустимий залишковий ризик.** Час задає кінець погодженого строку. `testSettlesOnceAtEndAndPaysProviderViaCredit` та `testFuzz_AcceptanceAndSettlementRespectTimeBounds` повторно пройшли перевірки до й на межі `endsAt`. |
| 3 | `timestamp`, Low / Medium | `StorageDeal.acceptDeal`, 108–118, порівняння 112 | Транзакція визначеного провайдера приймається за `block.timestamp <= acceptBy`. Надсилання до дедлайну не гарантує вчасного включення. | **Допустимий залишковий ризик.** Збережено включну межу. `testAcceptsOnlyDesignatedProviderAtDeadlineAndOnlyOnce` підтвердив прийняття на дедлайні, а `testRefundsOnlyExpiredUnacceptedDealToOwner` — відхилення прийняття після нього. |
| 4 | `timestamp`, Low / Medium | `StorageDeal.createDeal`, 74–104, порівняння 83–84 | Новий `acceptBy` має бути строго в майбутньому. Транзакція з коротким запасом часу може бути відхилена, якщо до включення дедлайн уже настав. | **Допустимий залишковий ризик.** Вимога перешкоджає створенню вже прострочених пропозицій. `testRejectsInvalidTermsIncludingTimeOverflow` підтвердив відхилення `acceptBy == block.timestamp` і неприпустимої суми дедлайну та строку. |
| 5 | `low-level-calls`, Informational / High | `StorageDeal.withdraw`, 145–153, виклик 150 | `.call{value: amount}` запускає код одержувача. Він може повернути помилку або виконати зворотний виклик до завершення `withdraw`. | **Інформаційне зауваження.** Виклик потрібний для виплати ETH у pull-payment. Кредит обнуляється до виклику, `nonReentrant` охороняє виведення, помилка переказу спричиняє `TransferFailed` із відновленням кредиту. `testWithdrawalRevertPreservesCreditAndEscrowBalance` та `testWithdrawalGuardRejectsNestedCallAndPaysCreditOnce` повторно пройшли. |

Підтверджених дефектів за цими повідомленнями та перевіреними ручними сценаріями не виявлено. Кожне повідомлення відповідає наявній конструкції в коді. Ложнопозитивних спрацьовувань не класифіковано. Повторна перевірка охопила цільові тести у складі повного набору і зведення Slither для того самого коду. Виправлень контрактів цей етап не потребував. [Детектори Slither](https://github.com/crytic/slither/wiki/Detector-Documentation), [повторний прогін тестів](evidence/security/forge-test.txt).

## Контрольний список безпеки

| Вразливість | Потенційний сценарій | Механізм захисту | Перевірка | Залишковий ризик |
| --- | --- | --- | --- | --- |
| Повторний вхід | Одержувач ETH під час `withdraw` пробує повторно зняти кредит або викликати іншу функцію. | `withdraw` читає лише `credits[msg.sender]`, спочатку обнуляє кредит і захищений `nonReentrant`. Відмова в отриманні ETH відкочує стан. У `settleDeal` і `refundExpired` кінцевий стан установлюється перед нарахуванням. | `testWithdrawalGuardRejectsNestedCallAndPaysCreditOnce`, `testWithdrawalRevertPreservesCreditAndEscrowBalance`, `invariant_DealStatesAndTerminalOutcomesMatchLedger`. | Зворотний виклик може виконати дозволене завершення чи повернення іншої угоди, змінити порядок подій і створити новий кредит. Він доступний для окремого наступного `withdraw`. Адреса, що завжди відхиляє ETH, не може вивести власний кредит цим API. |
| Контроль доступу | Сторонній адресат реєструє файл, публікує аудит, змінює ролі, модель або паузу. | Адміністратор керує версіями й ролями `ModelAudit`, паузами та заміною оракула. `ORACLE_ROLE` допускає реєстрацію, `AUDITOR_ROLE` — аудит через `FileRegistry`, `REGISTRY_ROLE` — підписування запису аудиту від імені реєстру. У `FileRegistry` звичайні `grantRole` і `revokeRole` відхиляють `ORACLE_ROLE`. `renounceRole` перевіряє адресу самого виклику в OpenZeppelin і очищає адресу оракула лише за його самовідмови. | Тести ротації, відмови від ролі, ролей аудиту та історії. `invariant_OnlyTheCurrentOracleHasTheRole`. У `oracle/deploy_local.py` перевірено передані адреси, послідовність розгортання і читання фактично призначених ролей після `grantRole`. | Останній `DEFAULT_ADMIN_ROLE` може сам відмовитися від ролі або втратити ключ. Автоматичного відновлення цього доступу немає. Компрометація адміністратора дає змогу змінювати ролі й версії моделі, зробити оракула нечесним або заблокувати нові операції паузою. Прямого доступу до чужих кредитів адміністративна роль не дає. |
| Точність та переповнення | Величини біля межі типів можуть спричинити переповнення ціни або втрату старших бітів кінцевого часу. | `uint64 sizeBytes` і `uint128 rate` розширюються до `uint256` перед множенням. Добуток менший за `2^192`, `msg.value` має точно збігатися з оплатою. `acceptBy + term` перевіряється в `uint256` відносно `uint64.max`, тому при `timestamp <= acceptBy` приведення `endsAt` безпечне. Кредити додаються з перевіркою переповнення і походять з уже внесених сум. SSIM перевіряється в цілій шкалі `0–10_000`, оракул перевіряє скінченність та діапазон і застосовує `floor(score × 10_000)`. | `testFuzz_ExactPriceAcrossFullSizeAndRateWidths`, `testAcceptsLargestRepresentableEndTimestamp`, `testRejectsUnderpaymentOverpaymentAndChecksWidePrice`, граничні тести SSIM і Python-тести вимірювання. | Ціла шкала має крок `0,0001`. Якість вимірювання залежить від позаланцюгового декодування та узгодженої реалізації SSIM. |
| Відмова в обслуговуванні | Довгий CID або зовнішній одержувач створює витрати газу. Пауза чи недоступність IPFS затримує робочий процес. | Цикли перевірки CID виконуються лише для довжин 46 і 59 байтів та мають відповідно до 44 і 51 ітерації. Операції з угодами та кредитами звертаються до окремих записів. Пауза `FileRegistry` блокує реєстрацію. Пауза `StorageDeal` блокує створення й прийняття, залишає `settleDeal`, `refundExpired` і `withdraw` доступними. Виплати незалежні, за помилки одержувача відкочується лише його транзакція. | `testValidatesSupportedCidForms`, `testPauseEventsAndUnpauseRestoresCreatingAndAccepting`, `testPausedSystemStillAllowsHistoricalAuditSettlementRefundAndWithdrawal`, тест відмови одержувача, Python-тест недоступного IPFS. | Одержувач із постійною відмовою залишає власні кошти кредитом. Пауза може дати пропозиціям прострочитися, після чого власник може ініціювати повернення. IPFS може не відповісти до тайм-ауту позаланцюгового клієнта. Це не блокує дозволені контрактні переходи. |
| Залежність від часу | Включення транзакції в інший слот впливає на її результат біля дедлайну. | Створення потребує `acceptBy > now`. Прийняття дозволено до та включно з `acceptBy`. Завершення можливе з `endsAt`, повернення `Created` — після `acceptBy`. `endsAt` рахується від прийняття. Час блока використовується для дедлайнів, без випадкових рішень. | `vm.warp` покриває точні межі. `testFuzz_AcceptanceAndSettlementRespectTimeBounds` перевіряє різні строки й моменти прийняття. | Час підписання чи надсилання транзакції може відрізнятися від часу блока її включення. Пропущені слоти та затримка включення відчутні біля межі. Пауза не продовжує `acceptBy`. |
| Front-running | Публічна транзакція в mempool розкриває `requestId`, учасників і умови. Порядок реєстрації, паузи, заміни оракула й деактивації моделі може змінити результат. | Скопійований `requestId` не дає сторонньому `ORACLE_ROLE`. `createDeal` перевіряє власника, а `acceptDeal` — визначеного провайдера. Умови й `msg.value` задає підписана транзакція створення. `replaceOracle` атомарно змінює повноваження. Реєстрація перевіряє активність моделі у стані виконання. | Тести дубля, чужого власника, стороннього провайдера, старого оракула, неактивної моделі та незмінності попередніх записів. Порядок політик перевірено за умовами в коді. | Транзакція чинного, зокрема скомпрометованого, оракула може бути включена до паузи, ротації або `setActive(false)`. Після підтвердженої ротації стара адреса втрачає право реєструвати. |
| Компрометація оракула | Власник ключа надає неправдивий результат або займає `requestId`. | Один чинний оракул, перевірки формату, порога і версії моделі, відхилення повторного `requestId`, `pause` і `replaceOracle`. | `testRejectsLowMeasuredSsimDespiteHighPrediction`, `testReplacesOracleAtomicallyAndBlocksGenericRoleChanges`, `invariant_OnlyTheCurrentOracleHasTheRole`. | До включення захисної транзакції неправдиві дані можуть пройти всі контрактні перевірки. Вже прийнятий запис залишається в історії. |
| Цілісність файлів | Отримані байти підмінено або оракул зафіксував іншу пару файлів до реєстрації. | Оракул обчислює SHA-256 сирих байтів оригіналу та стисненого файла. Перевірка читає `compressedHash` і CID з `getFile` та звіряє SHA-256 отриманих байтів. CID адресує дані в IPFS. Окремий `modelInputHash` описує канонічно закодовані вхідні ознаки. Запис реєстру можна створити лише раз. | Python-вектор `modelInputHash`, перевірки змінених байтів, демонстрація в Anvil та `invariant_MetadataRemainsEqualToOriginalSubmission`. | Перевірка підтверджує збіг байтів із зафіксованим хешем. Підмінені до реєстрації байти можуть відповідати неправдивим, але внутрішньо узгодженим метаданим. |
| Економічна безпека | Повторний кредит чи виведення, витрата чужого кредиту або помилковий облік примусово надісланого ETH. | Точний депозит резервується в `Created`. Обов’язок триває в `Active`. Лише один кінцевий перехід переводить суму в кредит визначеного одержувача. `withdraw` прив’язаний до `msg.sender`. Платоспроможність означає `balance >= відкриті зобов’язання + невиведені кредити`. | `invariant_SolventWithExactAccountCredits`, `invariant_DealStatesAndTerminalOutcomesMatchLedger`, `testSettlementsAccumulateCreditAndLeavePendingEscrowLocked`, `testUncreditedAccountCannotWithdrawAnotherAccountsCredit`. | Примусово надісланий ETH може збільшити баланс без створення кредиту. Надлишок не розподіляється. Система зберігає відкриті зобов’язання, доки хтось не виконає дозволений перехід. |
| Тривалість зберігання | Провайдер одержує кредит після строку, хоча файл був недоступний частину часу. | CID дозволяє адресувати файл, хеш — перевірити вміст, локальний pin підтримує збереження на конкретному вузлі. `settleDeal` перевіряє лише стан і часову межу погодженої угоди. | Перевірено умови `settleDeal` і позаланцюгову демонстрацію отримання й перевірки CID у конкретний момент. | Реєстрація CID і завершення угоди не доводять доступність файла протягом усього строку. У поточному протоколі немає доказу зберігання чи спору щодо доступності. |

Адреси `ModelAudit` у `FileRegistry` та `FileRegistry` у `StorageDeal` задаються як `immutable`. Конструктори перевіряють наявність коду. Сценарій розгортання створює потрібні контракти й звіряє адресу реєстру, адресу оракула й ефективні ролі. Адміністратор `ModelAudit` може видати `REGISTRY_ROLE` іншій адресі. Це привілейована операція, яка впливає на довіру до подій аудиту. Історію можна доповнювати для деактивованих моделей. [Розгортання](../../oracle/deploy_local.py), [керування доступом OpenZeppelin](https://docs.openzeppelin.com/contracts/5.x/access-control).

`modelInputHash` обчислюється через SHA-256 версійованої послідовності з п’ятьма ознаками та параметрами кодека й якості. Він відокремлений від SHA-256 файлів і від CID, який описує представлення даних у IPFS. Контракт перевіряє ненульові значення хешів і формат CID. Відповідність CID байтам, канонічність ознак і фактичний SSIM перевіряються поза ланцюгом. [Канонічний формат з контрольним вектором](contracts-implementation.md), [позаланцюгова перевірка](ipfs-oracle-implementation.md), [докази демонстрації в Anvil](evidence/demo.log).

## Відповіді на запитання захисту

**№ 2. Що зможе зробити зловмисник, який отримав ключ оракула?** Поки адреса активна й реєстрацію не поставлено на паузу, вона може зареєструвати довільного власника, підставити хеші, CID, розміри, заявлений фактичний SSIM і прогноз, якщо поля відповідають формату, заявлений SSIM досягає порога, а зазначена модель активна. Вона також може зайняти вільний `requestId`. Контракт не декодує зображення, не обчислює SSIM і не перевіряє правдивість прогнозу. Після включення `pause` реєстрація зупиняється до зняття паузи, а `replaceOracle` відкликає роль скомпрометованої адреси. Раніше додані записи залишаються доступними для читання та аудиту. Для виявлених неправдивих записів можна опублікувати окремий аудит і виключити їх із позаланцюгового процесу створення нових угод. Один лише ключ оракула не дає адміністративних повноважень чи доступу до чужих кредитів.

**№ 4. Яке зауваження статичного аналізатора є хибнопозитивним і чому?** У фактичному звіті хибнопозитивних зауважень не виявлено. Чотири повідомлення `timestamp` відповідають наявним порівнянням дедлайнів із часом блока. `low-level-calls` точно вказує на наявний зовнішній виклик. Захист від повторного входу й відновлення кредиту обмежують ризики цього виклику, що пояснює його інформаційну класифікацію.

## Повторні перевірки та збереження стану

| Перевірка | Фактичний результат | Доказ |
| --- | --- | --- |
| `forge fmt --check` та `forge build` | Код `0` в обох команд. Forge повторив наявні примітки стилю про назви `immutable`. Компіляцію production-контрактів з підтвердженими параметрами окремо виконав Slither. | [Форматування](evidence/security/forge-fmt-check.txt), [збірка](evidence/security/build.txt) |
| `forge test -vv` | 61 пройшов, 0 упало, 0 пропущено. 50 звичайних, 5 fuzz по 256 генерацій, 5 stateful-інваріантів по 128 послідовностей глибиною 64 і 1 smoke. | [Тести Forge](evidence/security/forge-test.txt) |
| `forge coverage` та `forge coverage --report lcov` | 61 тест пройшов у кожному запуску. У трьох production-контрактах враховано 155/155 рядків і 35/35 гілок. | [Покриття (архів)](evidence/archived-materials.md), [журнал LCOV (архів)](evidence/archived-materials.md), [LCOV](evidence/security/lcov.info) |
| `forge test --gas-report` | Код `0`, 61 тест пройшов. Звіт збережено окремо від початкової бази вимірів. | [Повторний звіт газу](evidence/security/forge-gas-report.txt) |
| `python -m unittest discover -s tests/python -v` | 9 пройшло в наявному середовищі оракула, 0 помилок і пропусків. | [Python-тести](evidence/security/python-tests.txt) |
| `git diff --check` та `git status --short` | Обидві команди завершилися з кодом `0`. | [Перевірка Git](evidence/security/git-checks.txt) |

| Виробничий контракт | Рядки | Гілки |
| --- | ---: | ---: |
| `FileRegistry` | 77/77 (100 %) | 16/16 (100 %) |
| `ModelAudit` | 24/24 (100 %) | 5/5 (100 %) |
| `StorageDeal` | 54/54 (100 %) | 14/14 (100 %) |
| Разом | 155/155 (100 %) | 35/35 (100 %) |

Під час вимірювання `forge coverage` тимчасово вимикає оптимізатор для інструментації. У журналі залишено попередження про вузли AST і прив’язки ділянок. Відсотки охоплюють елементи, які Forge зміг врахувати. [Обмеження покриття](testing.md).

Порівняння SHA-256 підтвердило ідентичність контрактів, `foundry.toml`, початкового звіту газу, ноутбука та DOCX до й після етапу. `oracle.local_demo` лишився доказом етапу 4, бо поведінка та ABI контрактів залишилися тими самими. [Перевірка хешів](evidence/security/state-after.json).

## Відтворення в Windows Git Bash

Виконувати з кореня репозиторію з підготовленими залежностями Foundry і Python 3.12 в `.venv`. Середовище аналізатора активується перед кожним новим запуском.

```bash
.venv/Scripts/python.exe -m venv .venv-security
source .venv-security/Scripts/activate
python -m pip install --only-binary=:all: -r security/requirements.txt
python -m pip check
slither --version
crytic-compile --version
forge --version

mkdir -p .security-tmp
export PYTHONUTF8=1
export FOUNDRY_OUT=.security-tmp/out
export FOUNDRY_CACHE_PATH=.security-tmp/cache
export FOUNDRY_OFFLINE=true
scope='(^|[\\/])(lib|tests|script)[\\/]'
run_dir=$(mktemp -d .security-tmp/run.XXXXXX)
status=0
slither . --exclude-dependencies --filter-paths "$scope" --disable-color \
  --json "$run_dir/slither.json" > "$run_dir/stdout.txt" 2> "$run_dir/stderr.txt" || status=$?
printf 'Slither exit=%s\n' "$status"
cat "$run_dir/stderr.txt"
```

Для скриншота в Git Bash виконати команди нижче після компіляції Slither з попереднього блока. У кадрі варто показати назви трьох контрактів, чотири повідомлення рівня Low та одне Informational. [Параметри запуску Slither](https://github.com/crytic/slither/wiki/Usage).

```bash
slither . --ignore-compile --foundry-build-info-directory .security-tmp/out/build-info \
  --exclude-dependencies --filter-paths "$scope" --print human-summary
```

Повторні перевірки з основними вихідними каталогами Foundry та середовищем оракула.

```bash
deactivate
unset FOUNDRY_OUT FOUNDRY_CACHE_PATH FOUNDRY_OFFLINE
export FOUNDRY_FUZZ_RUNS=256
export FOUNDRY_FUZZ_SEED=0x434841494e434f4d5052455353
export FOUNDRY_INVARIANT_RUNS=128
export FOUNDRY_INVARIANT_DEPTH=64
export FOUNDRY_INVARIANT_FAIL_ON_REVERT=true
export FOUNDRY_INVARIANT_SHOW_METRICS=true
forge fmt --check
forge build
forge test -vv
forge coverage
forge coverage --report lcov
forge test --gas-report
.venv/Scripts/python.exe -m unittest discover -s tests/python -v
git diff --check
git status --short
```

## Висновки

Slither видав чотири повідомлення про часові межі й одне про виклик виплати ETH. Ручна перевірка та тести показали, що межі узгоджені з переходами стану угоди, а захист виплат зберігає кредит за помилки і відхиляє вкладене виведення. Залишкові ризики охоплюють включення транзакцій біля дедлайнів та перед відгуком повноважень, компрометацію адміністратора або оракула, адреси, що відхиляють ETH, і позаланцюгову доступність файлів. Наступний етап використовує той самий код для вимірювання газу.
