# Вимірювання й оптимізація газу ChainCompress

Лабораторна робота № 2, етап 7 · ХНУРЕ, ПЗПІ-23-9 · 30.11.2026.

## Мета і методика

Виміряти вартість розгортання і всіх доступних транзакцій зміни стану, зменшити витрати під час реєстрації файлів і створення угод та перевірити вимогу N08. Три точки порівняння отримано зі свіжих локальних розгортань. Для кожної транзакції використано поле `gasUsed` квитанції Anvil. `gasLimit` визначає доступний запас виконання, `estimateGas` дає оцінку перед відправленням, а `effectiveGasPrice` визначає ціну одиниці газу. Випадки з `status = 0` винесено в окрему таблицю. [Успішні операції](evidence/gas/gas-comparison.csv), [операції з revert](evidence/gas/gas-reverted.csv).

Використано Foundry й Anvil 1.3.1, Solidity `0.8.30+commit.73712a01`, EVM Prague, оптимізатор із 200 запусками та `via_ir = false`. OpenZeppelin Contracts 5.4.0 і forge-std 1.9.7 узято з наявного проєкту. Заглушка працювала у Python 3.12.14, ізольований Kubo 0.36.0 — офлайн. Порти підбиралися для кожного запуску. Anvil стартував з фіксованим генезисом, chain ID 31337, базовою комісією 1 Gwei, шістьма тимчасовими акаунтами та інтервалом часу блока одна секунда. Ролі, адреси, генезис, вхідні поля, дедлайни та порядок транзакцій звірено автоматично під час побудови таблиць.

До змін збережено SHA-256 трьох контрактів, конфігурації, матеріалів ЛР № 1 і історичного звіту газу. `forge build`, `forge test -vv` та `forge test --gas-report` пройшли. Додатковий `forge snapshot` охопив звичайні й smoke-тести. Ці звіти допомагають відтворити збірку та регресію. Показники у таблицях нижче отримано з квитанцій. [Стан до змін](evidence/gas/baseline-state.json), [початковий звіт Forge](evidence/gas/baseline-forge-gas-report.txt), [snapshot](evidence/gas/before.snap).

## Демонстраційні дані та угоди

У всіх трьох запусках заглушка заново виміряла JPEG розміром 4 958 байтів. Виміряний SSIM становив `0,9852129556065742`, поріг — `0,95`, записана оцінка — `9852`. Прогноз заглушки становив `9700` та 5 000 байтів. CID `bafkreidnloentfe5cx56h462jg3vhezt36eqncg5kio7ko7wo56vkme63a` має 59 ASCII-символів. Після отримання файла з Kubo перевірка SHA-256 прийняла справжні байти й відхилила підміну.

Власник створив угоду на 120 секунд із вікном прийняття 300 секунд і тарифом `10^12` wei/байт. Провайдер прийняв її, після чого час Anvil переміщено до `endsAt` і підтверджено перехід `Active → Settled`. Окрему неприйняту угоду повернено в першому блоці після `acceptBy`, перехід `Created → Refunded`. Для обох гілок перевірено суму резерву, нарахований кредит, обнулення кредиту під час `withdraw`, зміну балансу учасника з урахуванням мережевої комісії та подію `Withdrawal`. Основний аудит зроблено через `auditFile`, що додає подію `QualityAudited`. Додаткові заміри між виведенням та аудитом відновили робочі ролі. Аудит використовував той самий незмінний запис файла. [Записи й квитанції](evidence/gas/transaction-receipts).

Для транзакцій завершення та повернення задано запас газу 500 000, оскільки перша оцінка `eth_estimateGas` використовувала стан до запланованої позначки часу і повернула `TooEarly()`. Успішні квитанції підтвердили фактичне виконання в потрібному блоці. Для `forge snapshot` замінено непідтримуваний Rust regex look-ahead фільтром `--no-match-test`. [Перша оцінка транзакції](evidence/gas/demo-before-estimation-error.txt), [помилка фільтра snapshot](evidence/gas/baseline-snapshot-regex-error.txt).

## Кандидати

| Варіант | Спостереження за початковим кодом та `forge inspect` | Рішення |
| --- | --- | --- |
| Ущільнити внутрішній запис файла | Ідентифікатор зберігався у ключі й у значенні mapping. Адреса власника і компактні числові поля займали три слоти. | Ввести `StoredFile` із двома слотами для цих полів і відтворювати ідентифікатор з ключа в `getFile`. |
| Ущільнити внутрішній запис угоди | Ідентифікатор також дублював ключ. Адреса провайдера й тариф мали вільні байти, придатні для полів часу і стану. | Ввести `StoredDeal` і відтворювати ідентифікатор з ключа в `getDeal`. |
| Зчитувати для `createDeal` лише власника й розмір | Повний `getFile` читає та ABI-кодує 14 полів і динамічний рядок, хоча для створення угоди потрібні лише два поля. | Окремий компактний accessor потребував би додаткового зовнішнього селектора. Збережено наявний ABI. |
| Змінити зберігання CID | Рядок довжиною 59 байтів займає слот довжини та два слоти даних. Зберігання відбитка з відтворенням рядка могло б змінити вартість реєстрації, читання й розгортання. | Збережено вихідні форми CID і встановлені перевірки. Вимірів цього варіанта немає. |

Ініціалізація нових слотів через `SSTORE`, читання через `SLOAD`, calldata транзакції, розбір CID, виклик перевірки моделі та подія складають основні частини вартості реєстрації. `createDeal` має зовнішній виклик `getFile` і записує стан та суму. Перші й наступні зарахування кредиту виміряні окремо, оскільки стан слота перед записом впливає на його вартість. Розкладка показує кількість слотів, а наведені нижче квитанції показують загальну вартість. Розподіл усього `gasUsed` по окремих EVM-інструкціях не вимірювався. [Розкладка Solidity](https://docs.soliditylang.org/en/v0.8.30/internals/layout_in_storage.html), [метринг SSTORE](https://eips.ethereum.org/EIPS/eip-2200), [вартість першого доступу](https://eips.ethereum.org/EIPS/eip-2929).

## Оптимізація 1. Внутрішній запис файла

До зміни `_files` зберігав повний `FileRecord` з дубльованим `requestId`. Після зміни ключ лишився джерелом `requestId`, а `StoredFile` групує дрібні поля. Слот 0 містить `owner`, `sizeBytes`, `codec`, `quality`, `minSsim`. Слот 1 містить `actualSsim`, `predictedSsim`, `predictedSizeBytes`. Чотири 32-байтові хеші та заголовок `cid` займають слоти 2–6. Розмір фіксованої частини зменшився з 9 до 7 слотів. Два слоти байтів 59-символьного CID залишилися.

```solidity
// До
mapping(bytes32 fileId => FileRecord) private _files;
// У getFile
return file;

// Після
mapping(bytes32 fileId => StoredFile) private _files;
// У getFile
return FileRecord({
    requestId: fileId,
    owner: file.owner,
    // Інші поля копіюються з StoredFile у порядку зовнішнього кортежу.
});
```

`registerFile` зменшився з 300 910 до 256 671 gas, економія 44 239 gas (14,70 %). Читання реєстру під час `createDeal` подешевшало на 4 091 gas, `auditFile` — на 12 gas. Розгортання `FileRegistry` подешевшало на 12 450 gas, runtime-байткод зменшився з 7 046 до 6 987 байтів. Компромісом є явне збирання кортежу в `getFile`. Пройшов 61 тест. Покриття врахованих елементів і п’ять зауважень Slither збереглися. [Патч](evidence/gas/optimization-diffs/01-compact-file-record.patch), [розкладка до](evidence/gas/before-FileRegistry-storageLayout.json), [розкладка після](evidence/gas/after-opt1-FileRegistry-storageLayout.json), [покриття (архів)](evidence/archived-materials.md), [Slither](evidence/gas/slither-opt1.json).

## Оптимізація 2. Внутрішній запис угоди

Початковий `Deal` дублював `dealId` та зберігав провайдера й тариф у слабо заповнених слотах. `StoredDeal` бере ідентифікатор з ключа в `getDeal`. Провайдер, строк і стан об’єднані в слоті 1. Тариф, дедлайн прийняття і час завершення об’єднані в слоті 3. Слоти 0, 2 і 4 містять власника, файл і зарезервовану суму. Розмір зменшився з 7 до 5 слотів.

```solidity
// До
mapping(uint256 dealId => Deal) private _deals;
// У getDeal
return _requireDeal(dealId);

// Після
mapping(uint256 dealId => StoredDeal) private _deals;
// У getDeal
StoredDeal storage deal = _requireDeal(dealId);
return Deal({
    dealId: dealId,
    owner: deal.owner,
    // Інші поля копіюються з StoredDeal у порядку зовнішнього кортежу.
});
```

Перша угода подешевшала з 232 360 до 188 055 gas, економія 44 305 gas (19,07 %) відносно першої оптимізації. Розгортання `StorageDeal` подешевшало на 19 454 gas, runtime-байткод зменшився з 5 365 до 5 275 байтів. `acceptDeal` зріс на 3 045 gas, бо тепер час завершення і стан записуються в різні слоти. `refundExpired` зріс на 1 988 gas, бо окремо читає дедлайн і стан. `settleDeal` подешевшав на 103 gas. Виграш у створенні переважив ці витрати в основному сценарії та сценарії повернення. [Патч](evidence/gas/optimization-diffs/02-compact-deal.patch), [розкладка до](evidence/gas/before-StorageDeal-storageLayout.json), [розкладка після](evidence/gas/after-opt2-StorageDeal-storageLayout.json).

Обидві оптимізації незалежні за місцем зміни. Перша змінює тільки внутрішній запис реєстру, друга — тільки внутрішній запис угоди. JSON ABI кожного з трьох контрактів ідентичний на всіх трьох точках. Оптимізовані розкладки слід використовувати у свіжих розгортаннях. Застосування нового коду до раніше записаних слотів вимагало б окремої міграції. [Звірка ABI й розкладки](evidence/gas/evidence-verification.txt).

## Таблиця успішних операцій

У кожному запуску записано 51 квитанцію, з них 3 розгортання, 45 успішних викликів і 3 виклики з revert. Повний CSV зберігає кожен окремий виклик. У таблиці нижче повторні виклики з тим самим результатом згруповано. Повторне нарахування кредиту подано у власних рядках. Результати у gas. [Повна таблиця операцій](evidence/gas/gas-comparison.csv), [квитанції](evidence/gas/transaction-receipts).

| Транзакція | До | Після 1 | Після 1 і 2 |
| --- | ---: | ---: | ---: |
| ModelAudit.registerModel | 70 742 | 70 742 | 70 742 |
| ModelAudit.setActive(false) | 28 331 | 28 331 | 28 331 |
| ModelAudit.setActive(true) | 50 243 | 50 243 | 50 243 |
| ModelAudit.recordAudit напряму | 30 828 | 30 828 | 30 828 |
| ModelAudit.grantRole / повторна видача | 51 506 | 51 506 | 51 506 |
| ModelAudit.revokeRole | 29 564 | 29 564 | 29 564 |
| ModelAudit.renounceRole | 25 050 | 25 050 | 25 050 |
| FileRegistry.registerFile | 300 910 | 256 671 | 256 671 |
| FileRegistry.auditFile | 40 104 | 40 092 | 40 092 |
| FileRegistry.replaceOracle з чинної адреси | 58 356 | 58 356 | 58 356 |
| FileRegistry.replaceOracle після відмови оракула від ролі | 72 779 | 72 779 | 72 779 |
| FileRegistry.pause | 29 896 | 29 896 | 29 896 |
| FileRegistry.unpause | 29 943 | 29 943 | 29 943 |
| FileRegistry.grantRole / повторна видача | 51 536 | 51 536 | 51 536 |
| FileRegistry.revokeRole | 29 660 | 29 660 | 29 660 |
| FileRegistry.renounceRole, аудитор | 25 103 | 25 103 | 25 103 |
| FileRegistry.renounceRole, оракул | 29 312 | 29 312 | 29 312 |
| StorageDeal.createDeal, перша угода | 236 451 | 232 360 | 188 055 |
| StorageDeal.createDeal, наступна угода | 219 351 | 215 260 | 170 955 |
| StorageDeal.acceptDeal | 35 132 | 35 132 | 38 177 |
| StorageDeal.settleDeal, перший кредит | 57 193 | 57 193 | 57 090 |
| StorageDeal.settleDeal, наявний кредит | 40 093 | 40 093 | 39 990 |
| StorageDeal.refundExpired, перший кредит | 55 158 | 55 158 | 57 146 |
| StorageDeal.refundExpired, наявний кредит | 38 058 | 38 058 | 40 046 |
| StorageDeal.withdraw, власник або провайдер | 32 370 | 32 370 | 32 370 |
| StorageDeal.pause | 47 063 | 47 063 | 47 063 |
| StorageDeal.unpause | 25 143 | 25 143 | 25 143 |
| StorageDeal.grantRole / повторна видача | 51 077 | 51 077 | 51 077 |
| StorageDeal.revokeRole | 29 179 | 29 179 | 29 179 |
| StorageDeal.renounceRole | 24 621 | 24 621 | 24 621 |

У цій послідовності перша угода дорожча за наступну на 17 100 gas через ініціалізацію лічильника угод. Різниця між першим і наступним нарахуванням кредиту також дорівнює 17 100 gas. Окремі квитанції з revert охоплюють виведення без кредиту, повторне завершення і заборонене призначення ролі оракула. [Таблиця revert](evidence/gas/gas-reverted.csv).

## Розгортання та ефект оптимізацій

| Контракт | До, gas | Після 1, gas | Після 1 і 2, gas | Економія |
| --- | ---: | ---: | ---: | ---: |
| ModelAudit | 537 132 | 537 132 | 537 132 | 0 |
| FileRegistry | 1 685 288 | 1 672 838 | 1 672 838 | 12 450 (0,74 %) |
| StorageDeal | 1 269 494 | 1 269 494 | 1 250 040 | 19 454 (1,53 %) |
| Разом | 3 491 914 | 3 479 464 | 3 460 010 | 31 904 (0,91 %) |

| Показник | До | Після 1 | Після 1 і 2 | Ефект 1 до початкового | Ефект 2 до етапу 1 | Сумарна економія |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Основний сценарій | 702 160 | 653 818 | 612 455 | 48 342 (6,88 %) | 41 363 (6,33 %) | 89 705 (12,78 %) |
| `registerFile + createDeal` | 537 361 | 489 031 | 444 726 | 48 330 (8,99 %) | 44 305 (9,06 %) | 92 635 (17,24 %) |
| Сценарій повернення | 607 789 | 559 459 | 517 142 | 48 330 (7,95 %) | 42 317 (7,56 %) | 90 647 (14,91 %) |

Основний сценарій рахує шість успішних квитанцій `registerFile`, `createDeal`, `acceptDeal`, `settleDeal`, `withdraw` провайдера й `auditFile`. Внутрішній `recordAudit` врахований у `auditFile`. Сценарій повернення містить реєстрацію, створення наступної угоди, `refundExpired` і `withdraw` власника. Це замір гілки гарантійного повернення на вже розгорнутій системі з ініціалізованим лічильником. [Розгортання в CSV](evidence/gas/deployment-gas.csv), [усі три точки](evidence/gas).

## Перевірка N08

У типовому сценарії оракул реєструє 4 958 байтів з 59-символьним ASCII CID, а власник одразу створює першу угоду для того самого `fileId`. Тариф `10^12` wei/байт, строк 120 секунд, вікно прийняття 300 секунд, `msg.value = 4 958 000 000 000 000` wei. Поріг N08 зі звіту ЛР № 1 становить 450 000 gas для суми двох квитанцій при CID до 100 ASCII-символів.

| Версія | `registerFile` | `createDeal` | Сума, gas | Результат N08 |
| --- | ---: | ---: | ---: | --- |
| Початкова | 300 910 | 236 451 | 537 361 | Перевищення на 87 361 |
| Після оптимізації 1 | 256 671 | 232 360 | 489 031 | Перевищення на 39 031 |
| Після оптимізацій 1 і 2 | 256 671 | 188 055 | **444 726** | **Виконано, запас 5 274** |

Результат стосується виміряного типового сценарію. Інші допустимі значення, склад calldata і початковий стан можуть змінювати витрати. [Вимога N08 у звіті ЛР № 1](<../../labs/LR1_ChainCompress (2).docx>), [початковий замір](evidence/gas/gas-before.json), [перша оптимізація](evidence/gas/gas-after-opt1.json), [друга оптимізація](evidence/gas/gas-after-opt2.json).

## Графіки

![Газ операцій ChainCompress до і після оптимізацій](figures/gas/gas-functions.png)

[Операції керування ролями](figures/gas/gas-role-management.png), [діаграма вартості](figures/gas/scenario-cost.png). PNG збережено з роздільністю 220 dpi для вставлення у звіт.

## Вартість використання

Для моделювання взято 10 та 50 Gwei як ілюстративні ціни. Комісія у ETH дорівнює `gasUsed × gasPriceGwei × 10⁻⁹`. Сума в USD дорівнює результату в ETH, помноженому на **1 643,765 USD/ETH**. Coinbase повернув цей курс за 30.11.2026 UTC через публічний spot API. Значення у таблиці є розрахунками за квитанціями Anvil. [Документація API Coinbase](https://docs.cdp.coinbase.com/coinbase-app/track-apis/prices), [відповідь API](evidence/gas/eth-usd-coinbase.json), [дата запиту](evidence/gas/eth-usd-source.txt).

| Набір транзакцій після оптимізацій | Газ | 10 Gwei, ETH | 10 Gwei, USD | 50 Gwei, ETH | 50 Gwei, USD |
| --- | ---: | ---: | ---: | ---: | ---: |
| Розгортання трьох контрактів | 3 460 010 | 0,034600100 | 56,87 | 0,173000500 | 284,37 |
| Налаштування ролі реєстру й реєстрація моделі | 122 248 | 0,001222480 | 2,01 | 0,006112400 | 10,05 |
| Основний сценарій | 612 455 | 0,006124550 | 10,07 | 0,030622750 | 50,34 |
| Реєстрація та створення першої угоди | 444 726 | 0,004447260 | 7,31 | 0,022236300 | 36,55 |
| Сценарій повернення | 517 142 | 0,005171420 | 8,50 | 0,025857100 | 42,50 |

Початковий основний сценарій коштував би 0,007021600 ETH (11,54 USD) за 10 Gwei або 0,035108000 ETH (57,71 USD) за 50 Gwei. Таблиця CSV містить усі три точки й обидві ціни. [Повний розрахунок](evidence/gas/scenario-costs.csv).

Плата за зберігання окрема від комісій мережі. `storageFeeWei = 4958 × 10^12 = 4 958 000 000 000 000 wei`, або 0,004958 ETH за погоджений строк. У разі повернення власник одержує резерв, а мережеві комісії за вже виконані транзакції лишаються витраченими. Менший файл зменшує плату за цим тарифом. Газ EVM залежить від calldata, операцій і стану контрактів, оскільки самі байти JPEG зберігаються в Kubo.

## Функціональність і безпека

| Перевірка | Підтверджений результат | Доказ |
| --- | --- | --- |
| Форматування й компіляція | `forge fmt`, `forge fmt --check` і `forge build` пройшли. Наявні примітки стилю Forge збережено. | [Збірка](evidence/gas/forge-build.txt), [форматування](evidence/gas/forge-fmt-check.txt) |
| Solidity | 61 із 61, без пропусків або помилок. Окремо пройшли 5 fuzz-тестів по 1 000 генерацій і 5 інваріантів по 128 послідовностей глибиною 64. | [Тести](evidence/gas/forge-test.txt), [fuzz](evidence/gas/fuzz-tests.txt), [інваріанти](evidence/gas/invariant-tests.txt), [звіт газу Forge](evidence/gas/forge-gas-report.txt) |
| Покриття | Враховані рядки трьох контрактів: 156/156. Враховані гілки: 35/35. Forge використовував інструментацію та повідомив про обмеження прив’язки AST. | [Лог (архів)](evidence/archived-materials.md), [LCOV](evidence/gas/lcov.info) |
| Slither | По 4 Low і 1 Informational після кожної оптимізації, як на етапі 6. Збігаються детектори, функції, Impact і Confidence. | [Етап 6](evidence/security/slither-before.json), [після 1](evidence/gas/slither-opt1.json), [після 2](evidence/gas/slither-after.json), [звірка](evidence/gas/evidence-verification.txt) |
| Python і сумісність оракула | 9 із 9 тестів. Початковий `oracle.local_demo` пройшов окремо на фінальній збірці. Повний сценарій та повернення пройшли в кожній точці порівняння. | [Python](evidence/gas/python-tests.txt), [повтор демонстрації](evidence/gas/oracle-demo.txt), [фінальний сценарій](evidence/gas/demo-after-opt2.txt) |

Чотири зауваження Slither `timestamp` стосуються тих самих перевірок часу в `createDeal`, `acceptDeal`, `settleDeal` та `refundExpired`. Зауваження `low-level-calls` стосується виплати в `withdraw` із перевіркою результату, обнуленням кредиту до виклику й `ReentrancyGuard`. Нових зауважень не з’явилося. [Розбір етапу 6](security-analysis.md), [фінальний текст Slither](evidence/gas/slither-after.txt).

SHA-256 підтвердив, що серед трьох контрактів змінено тільки `FileRegistry` і `StorageDeal`. Хеші `foundry.toml`, історичного звіту газу та матеріалів ЛР № 1 збігаються. [Фінальні хеші](evidence/gas/final-hashes.json), [Git](evidence/gas/git-checks.txt).

## Відтворення в Windows Git Bash

Перед запуском підготувати Forge, Anvil, Kubo та `.venv` за інструкціями проєкту. Для повторного заміру фінальної версії використати новий каталог, щоб зберегти початкові докази. [Середовище](environment-setup.md), [налаштування IPFS](ipfs-oracle-implementation.md).

```bash
mkdir -p .chaincompress-local
run_dir=$(mktemp -d .chaincompress-local/gas-check.XXXXXX)
forge build
.venv/Scripts/python.exe -m oracle.gas_demo --stage after-opt2 --evidence-dir "$run_dir"
.venv/Scripts/python.exe -m oracle.local_demo
```

Для трьох етапів зробити окрему тимчасову копію вихідного дерева. У ній скасувати обидва патчі, виміряти базу й застосувати патчі по одному. Єдина відмінність Solidity між копіями — два патчі. Застосування патчів перевірено відносно зібраного фінального коду. Для оновленого `forge inspect` у копії спочатку виконати `forge build --extra-output storageLayout`, щоб артефакти містили потрібне поле.

```bash
root=$PWD
gas="$root/docs/lr2/evidence/gas"
mkdir -p .chaincompress-local
scratch=$(mktemp -d .chaincompress-local/gas-replay.XXXXXX)
replay="$root/$scratch"
cp -R contracts oracle script tests lib "$replay/"
cp foundry.toml remappings.txt "$replay/"
(
  set -e
  cd "$replay"
  patch --batch -p1 -R < "$gas/optimization-diffs/02-compact-deal.patch"
  patch --batch -p1 -R < "$gas/optimization-diffs/01-compact-file-record.patch"
  forge build
  "$root/.venv/Scripts/python.exe" -m oracle.gas_demo --stage before --evidence-dir "$replay/evidence"
  patch --batch -p1 < "$gas/optimization-diffs/01-compact-file-record.patch"
  forge build
  "$root/.venv/Scripts/python.exe" -m oracle.gas_demo --stage after-opt1 --evidence-dir "$replay/evidence"
  patch --batch -p1 < "$gas/optimization-diffs/02-compact-deal.patch"
  forge build
  "$root/.venv/Scripts/python.exe" -m oracle.gas_demo --stage after-opt2 --evidence-dir "$replay/evidence"
)
```

Таблиці й графіки формує окреме середовище Matplotlib 3.10.8. Для іншого каталогу замірів скопіювати туди збережену відповідь курсу та вказати `--evidence-dir` і `--figures-dir`.

```bash
.venv/Scripts/python.exe -m venv .chaincompress-local/gas-plot
.chaincompress-local/gas-plot/Scripts/python.exe -m pip install --only-binary=:all: -r script/requirements-gas.txt
export MPLCONFIGDIR="$(cygpath -aw .chaincompress-local/gas-plot/mpl-config)"
.chaincompress-local/gas-plot/Scripts/python.exe -m script.plot_gas
```

Для повторних перевірок використати ті самі параметри fuzz, інваріантів і Slither. Основні параметри компілятора задані в `foundry.toml`. [Команди Slither](security-analysis.md#відтворення-в-windows-git-bash).

```bash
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
FOUNDRY_FUZZ_RUNS=1000 forge test --match-contract ChainCompressFuzzTest --match-test '^testFuzz_' -vv
forge test --match-contract ChainCompressInvariantTest --match-test '^invariant_' -vv
.venv/Scripts/python.exe -m unittest discover -s tests/python -v
```

## Відповідь на запитання захисту № 5

**Яка функція найдорожча, з чого складається її газ і що дала оптимізація?** Серед виміряних викликів зміни стану найдорожча `FileRegistry.registerFile`. Початкові 300 910 gas включають запис кількох нових слотів, довгого CID, перевірки полів, читання активної моделі зовнішнім викликом, calldata та подію. Ущільнення запису і відтворення `requestId` з ключа усунули два слоти та зменшили витрати до 256 671 gas, на 14,70 %. Незалежне ущільнення угоди зменшило вартість `createDeal` із 232 360 до 188 055 gas відносно першої оптимізації. Разом пара реєстрації та створення угоди використала 444 726 gas за вимоги N08 у 450 000 gas.

## Висновки й обмеження

Два ущільнення внутрішнього сховища скоротили витрати основного сценарію на 89 705 gas (12,78 %). Перевірки функціональності, ABI та Slither підтвердили збереження сценаріїв і правил. Межі експерименту задають один відтворюваний JPEG, підтримана форма CID, фіксовані ролі та виміряний стан слотів. Комісії в ETH і USD розраховані за двома сценаріями ціни газу й зафіксованим курсом. Для вже записаного стану потрібна окрема міграція, а фактична доступність файлів лишається обов’язком позаланцюгового сховища.
