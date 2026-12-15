# Розгортання і наскрізна демонстрація ChainCompress у Sepolia

У тестовій мережі виконано **11 із 11 успішних транзакцій** для розгортання, реєстрації моделі та файла, угоди зберігання, виплати й аудиту. Для розгорнутих контрактів Etherscan показує **Source Code Verified — Exact Match**. Ціль N08 у Sepolia перевищено. [Експорт сценарію](evidence/sepolia/sepolia-main-scenario.json) · [Незалежна звірка RPC і Etherscan](evidence/sepolia/sepolia-rpc-verification.json)

## Середовище, ролі та адреси

- Sepolia, chain ID `11155111`. Зафіксовано канонічний genesis, публічні квитанції та блоки. Локальну репетицію виконано в Anvil 1.3.1 з Prague та ізольованим Kubo 0.36.0.
- Коміт виробничих джерел `58088fd0bb816b7da34d4469259a583494c9c3e9`. Збірка використовує Solidity `0.8.30+commit.73712a01`, EVM Prague, optimizer 200, `via_ir = false` і OpenZeppelin Contracts 5.4.0. Контрольні SHA-256 джерел, конфігурації та фактичного runtime-байткоду є в доказах. Звірка з артефактами враховує позиції `immutable`. Адреси залежностей перевірено окремими викликами контрактів.
- Адміністратор, оракул, аудитор, власник і провайдер використовували п’ять різних демонстраційних адрес. Конструктори встановили адміністративні ролі, `ORACLE_ROLE` і `AUDITOR_ROLE`. Окремою транзакцією `FileRegistry` отримав `REGISTRY_ROLE` у `ModelAudit`.

| Контракт | Адреса Sepolia | Верифікований код | Скриншот |
|---|---|---|---|
| `ModelAudit` | `0x63875cf531cAdF2F7fd1B2d23b61BEDEbde6e044` | [Etherscan](https://sepolia.etherscan.io/address/0x63875cf531cAdF2F7fd1B2d23b61BEDEbde6e044#code) | [Exact Match](evidence/sepolia/screenshots/ModelAudit.png) |
| `FileRegistry` | `0x8d367f71024eD7d8Fc4072570B062bFcb9Eb2656` | [Etherscan](https://sepolia.etherscan.io/address/0x8d367f71024eD7d8Fc4072570B062bFcb9Eb2656#code) | [Exact Match](evidence/sepolia/screenshots/FileRegistry.png) |
| `StorageDeal` | `0x50A35E48999FB8cC0c9B1035d0c7Bed410A908EA` | [Etherscan](https://sepolia.etherscan.io/address/0x50A35E48999FB8cC0c9B1035d0c7Bed410A908EA#code) | [Exact Match](evidence/sepolia/screenshots/StorageDeal.png) |

Верифікацію виконано через Forge 1.3.1 та Etherscan API V2 з аргументами конструкторів і Standard JSON Input. Статус Exact Match підтверджено на сторінках коду після завершення Forge. [Параметри верифікації](evidence/sepolia/verification-v2-arguments.txt) · [Звірка байткоду та ролей](evidence/sepolia/sepolia-rpc-verification.json)

## Результат головного сценарію

| Показник | Фактичне значення |
|---|---|
| Файл | Синтетичний JPEG, quality 85, 4 958 байтів |
| SSIM | 0,9852129556065742, поріг 0,95, у контракті 9 852 / 10 000 |
| Прогноз заглушки | SSIM 9 700 / 10 000, прогнозований розмір 5 000 байтів |
| `fileId` | `0xd9d8db783348b36f32a38603a8eb5e4500e445955edf2f09b6265eb6f25bd9f3` |
| CIDv1 | `bafkreidnloentfe5cx56h462jg3vhezt36eqncg5kio7ko7wo56vkme63a` (59 символів) |
| Угода | `dealId = 1`, кінцевий стан `Settled (2)` |
| Термін | 120 с. Прийнято о 23:44:12 UTC 01.12.2026, `endsAt` о 23:46:12, завершено в блоці о 23:46:24 |
| Плата за зберігання | 4 958 байтів × 1 000 000 000 wei/байт = **4 958 000 000 000 wei**, або **0,000004958 Sepolia ETH** |
| Виплата | Кредит після завершення 4 958 000 000 000 wei. Системний лог переказу підтверджує оплату провайдеру. Після виведення кредит і баланс контракту на блоці виплати дорівнювали нулю |
| Аудит | `QualityAudited` із фактичним SSIM 9 852, версією моделі та хешем доказу `0xb3129b6440e8edb43e6fb73b59c9b58d8ea2e0e2389cfca70a324659804771e2` |

Перевірка під час фіналізації повторно прочитала всі поля запису з `FileRegistry`, дані моделі з `ModelAudit`, угоду та кредит із `StorageDeal`. Кредит звірено на блоках завершення і виплати. Хеш матеріалу аудиту повторно обчислено з фактичних результатів обох перевірок цілісності та звірено з подією. [Результати звірки](evidence/sepolia/sepolia-rpc-verification.json)

### Цілісність файла

| Копія для того самого `fileId` | SHA-256 фактичних байтів | Результат |
|---|---|---|
| Справжній JPEG, отриманий з Kubo за CID | `6d5b88d9949d15fbe3f3da49b7539333df890688dd521df53bf6777d55309ed8` | 4 958 байтів, `accepted = true` |
| Локальна підмінена копія | `5864b680f1a5b57749120c824a29ca9dbe001cfeb48efaac9be02dbc505c4ddd` | 4 906 байтів, `accepted = false` |

Очікувані SHA-256 і розмір у двох перевірках взято з одного запису Sepolia. Справжній JPEG повторно отримано з локального IPFS та підтверджено рекурсивний pin. Підміну змодельовано передаванням змінених байтів перевіряльнику. [Метадані, хеші та обидва результати](evidence/sepolia/sepolia-main-scenario.json)

## Квитанції й витрати

Усі транзакції мають `status = 1`. Таблиця використовує `gasUsed` і `effectiveGasPrice` з фактичних квитанцій. Комісію мережі обчислено як їхній добуток. CSV містить показники й комісії за кожною транзакцією в обох середовищах. Плата за зберігання обліковується окремо. [CSV](evidence/sepolia/sepolia-gas.csv) · [Квитанції Anvil](evidence/sepolia/anvil-verified/transactions.json)

| Транзакція | Anvil, gas | Sepolia, gas | Ціна Sepolia, wei/gas | Комісія Sepolia, wei | Блок та квитанція |
|---|---:|---:|---:|---:|---|
| `deploy.ModelAudit` | 537 132 | 3 571 818 | 100 000 008 | 357 181 828 574 544 | [12 252 794](https://sepolia.etherscan.io/tx/0xe610e77b3196c0deb81e15a9630b7c88c13c3b2aa311e0701a91debe9b00ec29) |
| `deploy.FileRegistry` | 1 672 838 | 11 474 054 | 100 000 008 | 1 147 405 491 792 432 | [12 252 796](https://sepolia.etherscan.io/tx/0xb33f595eadef9b1b0e053e946a057c02dbbb1796241c2423b4e93acb61969926) |
| `deploy.StorageDeal` | 1 250 040 | 8 597 820 | 100 000 008 | 859 782 068 782 560 | [12 252 798](https://sepolia.etherscan.io/tx/0x9c6f0578cb31b50518890307df4b9625b079762139f5f78febc00a1eb4a46c38) |
| `grantRegistryRole` | 51 506 | 133 526 | 100 000 008 | 13 352 601 068 208 | [12 252 800](https://sepolia.etherscan.io/tx/0x48092c0efb90e18783aef1540de0cdcf9effbae606d8ab86a87b94ffb76995bf) |
| `registerModel` | 70 742 | 240 782 | 100 000 008 | 24 078 201 926 256 | [12 253 342](https://sepolia.etherscan.io/tx/0xab75a1922964c8f4b52e74925817b5c85fc746be39028b896ab92c5a15eb4214) |
| `registerFile` | 256 671 | 1 042 639 | 100 000 008 | 104 263 908 341 112 | [12 253 345](https://sepolia.etherscan.io/tx/0xd31a3525b7db1db1a6df82efddae67e9ecf2cc1c92ff9bde1dfad77855d31732) |
| `createDeal` | 188 043 | 716 351 | 100 000 008 | 71 635 105 730 808 | [12 253 348](https://sepolia.etherscan.io/tx/0x5ccea9ab2a7dc8919aa3a378e271e9fc3f637794a09b7c20e02104993bf17d58) |
| `acceptDeal` | 38 177 | 46 577 | 100 000 008 | 4 657 700 372 616 | [12 253 351](https://sepolia.etherscan.io/tx/0x4bb6ac37058d0627a8e671c2e7d5858f9fbef6f6548ed7d668600e923f2c3cfc) |
| `settleDeal` | 57 090 | 146 310 | 100 000 009 | 14 631 001 316 790 | [12 253 361](https://sepolia.etherscan.io/tx/0xd59a0bdcc99f42c39506b6a9b4054d44e0d0c27787fb6ac39cd1f4583af730bd) |
| `withdraw` | 32 370 | 40 536 | 100 000 009 | 4 053 600 364 824 | [12 253 363](https://sepolia.etherscan.io/tx/0x9c71237bce7977399232fb7fda7fef18084a907a35ad98ddba7212b780f5ff00) |
| `auditFile` | 40 092 | 34 580 | 100 000 008 | 3 458 000 276 640 | [12 253 393](https://sepolia.etherscan.io/tx/0xa8f1578a0e09e3c7a2621d3c67cd9ffb5b7354a7c119688300eebfb01d840d1b) |

| Підсумок | Anvil, gas | Sepolia, gas | Комісія, локальний ETH Anvil | Комісія, Sepolia ETH |
|---|---:|---:|---:|---:|
| Створення трьох контрактів | 3 460 010 | 23 643 692 | 0,003331637515992320 | 0,002364369389149536 |
| Розгортання з налаштуванням ролі | 3 511 516 | 23 777 218 | 0,003372441628773752 | 0,002377721990217744 |
| Головний сценарій із реєстрацією моделі | 683 185 | 2 267 775 | 0,000386760721579299 | 0,000226777518329046 |
| Головний сценарій від реєстрації файла до аудиту | 612 443 | 2 026 993 | 0,000336817568934711 | 0,000202699316402790 |
| Усі 11 транзакцій | 4 194 701 | 26 044 993 | 0,003759202350353051 | **0,002604499508546790** |

Усі мережеві комісії плюс плата за зберігання, за обліком сценарію, становили **0,002609457508546790 Sepolia ETH**. Сукупний ліміт становив 0,03 Sepolia ETH, а погоджена максимальна ціна газу — 0,5 Gwei. Комісії Anvil і Sepolia обчислено за цінами газу в кожному окремому прогоні. Розрахунок вартості в ETH і USD за однакових припущень збережено в окремому експерименті етапу 7 з цінами 10 та 50 Gwei. [Аналіз оптимізацій і вартості](gas-analysis.md)

![Витрати газу ChainCompress за квитанціями Anvil і Sepolia](figures/gas/sepolia-vs-anvil.png)

### Відмінності правил газу

Anvil виконував сценарій за правилами Prague. У Sepolia Glamsterdam активувався 6 жовтня 2026 року. Ціль Prague у налаштуваннях Solidity визначає сумісність байткоду, а тарифи виконання встановлює активний форк мережі. EIP-8037 ввів окремий облік газу за створення стану. Ціна запису байта runtime-коду зросла з 200 до 1 530, а створення нового слота має складову 97 920 state gas. EIP-8038 змінив витрати доступу й запису стану, а EIP-7976 підвищив нижню межу вартості calldata. [Активація Sepolia](https://blog.ethereum.org/en/2026/09/17/glamsterdam-testnet-announcement) · [EIP-8037](https://eips.ethereum.org/EIPS/eip-8037) · [EIP-8038](https://eips.ethereum.org/EIPS/eip-8038) · [EIP-7976](https://eips.ethereum.org/EIPS/eip-7976)

Сумарні 14 361 байт runtime-коду дають приблизно 19,1 млн додаткових одиниць за тарифом запису. Три контракти фактично потребували на 20 183 682 gas більше під час розгортання в Sepolia. Дорогі записи метаданих і нової угоди також відповідають підвищенню ціни створення стану. Порівняння за квитанціями не ізолює внесок кожного opcode, а адреси, часові аргументи та стан двох мереж відрізняються. Виміри «до → після» двох оптимізацій зроблено окремо за однакових правил Prague. [Історичний експеримент оптимізації](gas-analysis.md)

### Перевірка N08

| Середовище | `registerFile`, gas | `createDeal`, gas | Сума, gas | Ціль, gas | Результат |
|---|---:|---:|---:|---:|---|
| Репетиція Anvil, Prague | 256 671 | 188 043 | 444 714 | 450 000 | **PASS**, запас 5 286 |
| Sepolia, Glamsterdam | 1 042 639 | 716 351 | 1 758 990 | 450 000 | **FAIL**, перевищення 1 308 990 |

У двох сценаріях JPEG мав 4 958 байтів, CID — 59 символів, а тариф — 1 000 000 000 wei/байт. Значення 444 726 gas з попереднього експерименту оптимізації належить до окремого прогону Anvil. Ціль 450 000 gas збережено без змін. [Квитанції репетиції](evidence/sepolia/anvil-verified/transactions.json) · [Фактичний результат Sepolia](evidence/sepolia/sepolia-rpc-verification.json)

## Декодування подій і продовження сценарію

У квитанціях `createDeal` і `withdraw` перед подіями `DealCreated` та `Withdrawal` є системний лог `Transfer(address,address,uint256)` з адреси `0xfffffffffffffffffffffffffffffffffffffffe`. Його за EIP-7708 створює протокол Sepolia під час переказу нативного ETH. У `createDeal` це переказ власник → `StorageDeal` із `msg.value`, а у `withdraw` — `StorageDeal` → провайдер через `call{value: amount}`. Суми, джерела, отримувачі та індекси 21 і 488 підтверджено в квитанціях. [EIP-7708](https://eips.ethereum.org/EIPS/eip-7708) · [Фактичні системні логи](evidence/sepolia/sepolia-rpc-verification.json)

Старий `process_receipt` пробував застосувати ABI однієї події до всіх логів квитанції. Він видавав `MismatchedABI` для системного `Transfer` і коректно повертав потрібну подію контракту. Це відтворено на обох реальних квитанціях. Тепер Python вибирає запис за адресою контракту й сигнатурою `topics[0]`, вимагає рівно один збіг і декодує його через `process_log`. Помилки декодування вибраного запису продовжують зупиняти виконання. Регресійний тест перевіряє квитанцію із системним логом, потрібною подією та однойменною подією стороннього емітента.

За повідомленням оператора, перший ввід пароля keystore аудитора завершився помилкою розблокування. Після повторного запуску з тим самим журналом `auditFile` успішно завершено. Журнал має 11 різних підтверджених хешів, одну квитанцію `auditFile` із nonce 0 та по одній очікуваній події реєстрації, створення угоди й виплати. Скрипт зберігає намір і nonce перед підписанням, а для попередніх кроків знаходить транзакції за хешем і перевіряє квитанції. [Журнал доказів і звірка подій](evidence/sepolia/sepolia-rpc-verification.json)

## Відтворення

Локальна репетиція піднімає окремі Anvil і Kubo, проходить весь сценарій і повторно викликає його для перевірки відновлення.

```bash
source .venv/Scripts/activate
forge build
mkdir -p .chaincompress-local
run_dir=$(mktemp -d .chaincompress-local/rehearsal.XXXXXX)
python -m oracle.rehearse_sepolia --evidence-dir "$run_dir/evidence"
```

Команди `deploy`, `seed` і `demo` одного модуля виконують розгортання, наповнення та сценарій окремо. Для Sepolia потрібні канонічна мережа, тестовий баланс, локальні зашифровані keystore, RPC і погодження на транзакції. Публічний прогін цієї лабораторної вже завершено. Запуск `verify-plan` нижче читає поточну мережу й ролі з наявного локального журналу та вимагає той самий коміт джерел. Після публікації підсумкового коміту адреси, стан верифікації та квитанції доступні через посилання Etherscan на цій сторінці. [Налаштування та команди Sepolia](sepolia-setup.ru.md)

```bash
source .venv/Scripts/activate
export CHAINCOMPRESS_SEPOLIA_RPC_URL="${SEPOLIA_RPC_URL:?Задайте SEPOLIA_RPC_URL}"
python -m oracle.demo_scenario verify-plan --network sepolia \
  --roles .chaincompress-local/sepolia-roles.json \
  --state-dir .chaincompress-local/sepolia \
  --max-fee-wei 500000000 --spend-cap-wei 30000000000000000
```

Для скриншота перевірки цілісності можна вивести збережені результати з експорту. У JSON збережено точні SHA-256, розмір і спільний `fileId`.

```bash
python - <<'PY'
import json
from pathlib import Path
path = Path("docs/lr2/evidence/sepolia/sepolia-main-scenario.json")
integrity = json.loads(path.read_text(encoding="utf-8"))["demo"]["integrity"]
for label in ("genuine", "tampered"):
    entry = integrity[label]
    print(label, "ACCEPTED" if entry["accepted"] else "REJECTED")
    print("fileId:", entry["fileId"])
    print("expected SHA-256:", entry["expectedSha256"])
    print("actual SHA-256:  ", entry["actualSha256"])
PY
```

Kubo працював офлайн і зберігав JPEG локально. Публічний запис CID і завершення угоди засвідчують реєстрацію та виконання правил виплати. Публічна доступність JPEG або його доступність протягом усього терміну зберігання не перевірялися. Заглушка генерує фіксований тестовий прогноз і вимірює фактичну якість локально. Контракт перевіряє роль, активність версії й числові умови та зберігає передане свідчення, а довіра до даних вимірювання залежить від оракула.

## Фінальні перевірки

| Перевірка | Результат |
|---|---|
| `forge fmt --check`, `forge build` | Код завершення 0. [Форматування](evidence/sepolia/final-checks/forge-fmt.txt) · [Збірка](evidence/sepolia/final-checks/forge-build.txt) |
| `forge test -vv` | 61 пройшов, 0 впало, 0 пропущено. Використано параметри CI, зокрема 256 fuzz-генерацій і 128 послідовностей інваріантів глибини 64. [Лог тестів](evidence/sepolia/final-checks/forge-test.txt) |
| `forge coverage`, LCOV, пороги 85 % | 156/156 рядків і 35/35 гілок для трьох виробничих контрактів. [Звіт](evidence/sepolia/final-checks/forge-coverage.txt) · [LCOV](evidence/sepolia/final-checks/lcov.info) · [Перевірка порогів](evidence/sepolia/final-checks/coverage-check.txt) |
| Slither 0.11.6, crytic-compile 0.4.2 | 0 High, 0 Medium, 4 Low, 1 Informational. Усі повідомлення відповідають розібраному звіту після оптимізацій. [Сканування](evidence/sepolia/final-checks/slither.txt) · [Перевірка політики](evidence/sepolia/final-checks/slither-check.txt) |
| Python | 17/17 тестів оракула та сценарію, зокрема регресія декодування. 17/17 тестів політик CI. [Оракул і сценарій](evidence/sepolia/final-checks/python-oracle.txt) · [Політики CI](evidence/sepolia/final-checks/python-ci.txt) |
| actionlint 1.7.7 і Git | Workflow пройшов локальну перевірку, `git diff --check` пройшов. [Лінтер](evidence/sepolia/final-checks/actionlint.txt) |

У початковому локальному запуску Windows-пісочниця обмежила доступ Forge до кешу сигнатур. Для Slither потрібно було активувати контекст наявного `.venv-security` через `VIRTUAL_ENV`. Повторна перевірка з доступом до кешу й параметрами CI завершилася успішно. У публікаційних копіях нових логів Forge та Slither префікс абсолютного шляху робочої теки замінено на `<repo>`. Вихідні логи збережено локально.

## Самоперевірка за методичкою ЛР 2

| Вимога | Стан і доказ |
|---|---|
| Щонайменше три контракти за діаграмою ЛР 1 та таблиця змін | Виконано. Три контракти, [таблиця змін](architecture-changes.md) і [діаграми](contracts-implementation.md). |
| Щонайменше три ролі, окрема роль оракула | Виконано. `DEFAULT_ADMIN_ROLE`, `REGISTRY_ROLE`, `ORACLE_ROLE`, `AUDITOR_ROLE`. [Ролі та API](contracts-implementation.md). |
| Скінченний автомат із тестами неприпустимих переходів | Виконано. Переходи `Created → Active → Settled` та `Created → Refunded`. [Тести](testing.md). |
| Результат, версія моделі й хеш входу зберігаються | Виконано. Прогноз оцінки й розміру, виміряний SSIM, `modelId`, `modelInputHash`. [Запис Sepolia](evidence/sepolia/sepolia-main-scenario.json). |
| Події на зміни стану, власні помилки й NatSpec | Виконано. [Таблиці функцій, подій і помилок](contracts-implementation.md). |
| Аварійна зупинка й заміна адреси оракула | Виконано. [Політика паузи та ротації](contracts-implementation.md). |
| Персональні дані й великі файли поза ланцюгом | Виконано. У сценарії використано синтетичний JPEG, у ланцюгу збережено CID, хеші, технічні метадані й тестові адреси. [Дані сценарію](evidence/sepolia/sepolia-main-scenario.json). |
| IPFS або база даних і хеш у контракті | Виконано. [Локальний pin і звірка з FileRegistry](evidence/sepolia/sepolia-rpc-verification.json). |
| Справжня й підмінена копії | Виконано. [Обидва результати](evidence/sepolia/sepolia-main-scenario.json). |
| Щонайменше 35 тестів, зокрема модульні, інтеграційні, негативні, час і події | Виконано. 61 Solidity-тест. [Методика](testing.md) · [Фінальний лог](evidence/sepolia/final-checks/forge-test.txt). |
| Покриття рядків і гілок ≥85 % | Виконано. Звіт і LCOV збережено. [Перевірка порогів](evidence/sepolia/final-checks/coverage-check.txt). |
| Статичний аналіз і розбір повідомлень | Виконано. [Звіт і розбір](security-analysis.md) · [Повторна перевірка](evidence/sepolia/final-checks/slither-check.txt). |
| Контрольний список вразливостей | Виконано. Повторний вхід, доступ, арифметика, DoS, час, front-running. [Ручний аналіз](security-analysis.md). |
| Газ усіх функцій зі зміною стану та розгортання | Виконано. [Повна таблиця функцій](gas-analysis.md) · [Квитанції головного сценарію](evidence/sepolia/sepolia-gas.csv). |
| Дві виміряні оптимізації | Виконано. [Три точки вимірювань](gas-analysis.md). |
| Стовпчикова діаграма | Виконано. [До і після](figures/gas/gas-functions.png) · [Anvil і Sepolia](figures/gas/sepolia-vs-anvil.png). |
| Вартість головного сценарію в ETH та USD за двох цін газу | Виконано. [Сценарії 10 і 50 Gwei, курс і дата](gas-analysis.md). |
| Три окремі команди розгортання, наповнення й головного сценарію | Виконано. [Відтворення в Anvil і Sepolia](sepolia-setup.ru.md). |
| Розгортання Sepolia, верифікація, адреси у звіті та README | Технічна частина виконана. Адреси наведено тут і в [README](../../README.md#розгортання-в-sepolia). Підсумковий DOCX готується окремо. |
| Робота заглушки з розгорнутими контрактами | Виконано. [Реєстрація та аудит у Sepolia](evidence/sepolia/sepolia-main-scenario.json). |
| Додаткове 1. Fuzz-тести й щонайменше три інваріанти | Виконано. [П’ять fuzz-тестів і п’ять інваріантів](testing.md). |
| Додаткове 2. CI починаючи з push і pull request | Виконано. Історичні прогони трьох jobs підтверджено, для підсумкового коміту потрібен новий запуск після публікації. [CI](ci-cd.md) · [Успішний запуск](https://github.com/frien9zone/Chaincompress/actions/runs/46711711662). |
| Додатковий проєктний критерій N08 з ЛР 1 | Anvil — **PASS**, Sepolia — **FAIL**. Ціль 450 000 gas збережено. |

## Скриншоти для підсумкового DOCX

Є три знімки Etherscan із верифікацією джерел. До DOCX залишилося підготувати наступні знімки з фактичних результатів.

1. `forge test -vv` з підсумком 61 тесту та `forge coverage` з рядками й гілками трьох контрактів.
2. Slither із п’ятьма зауваженнями й підсумком перевірки політики.
3. GitHub Actions із SHA, статусами трьох jobs і переліком артефактів. Після публікації використати прогін підсумкового коміту.
4. Квитанції Sepolia з реєстрацією моделі й файла, створенням, прийняттям, завершенням, виплатою й аудитом. Використати наведені посилання на успішні транзакції.
5. Результати `ACCEPTED` і `REJECTED` зі спільним `fileId` та очікуваним і фактичним SHA-256. Вивести їх із збереженого експорту за командою вище.

Для DOCX також підготовано таблицю архітектурних змін, діаграми, таблиці API, звіти тестування й безпеки, графіки газу, розрахунок за двох тарифів і цю самоперевірку. [План і матеріали за етапами](PLAN.md)

## Підготовка публікації

Окремий маніфест охоплює зміни після останнього опублікованого коміту `lab2-blockchain`. Перевірено шляхи, вміст текстових кандидатів і три знімки Etherscan. Первинні DOCX, локальна конфігурація, keystore, стан IPFS і необроблені діагностичні копії залишаються локально. Після погодження публікації підсумковий коміт потребує нового прогону GitHub Actions. [Маніфест](evidence/sepolia/publication-files.txt) · [Результати перевірки](evidence/sepolia/publication-audit.txt)
