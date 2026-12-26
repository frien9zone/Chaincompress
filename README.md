# ChainCompress

Навчальний проєкт зі зберігання стиснених зображень в IPFS та обліку угод в Ethereum. Автори — Зінченко Г.Є. та Кадигроб Т.А., ПЗПІ-23-9.

## Призначення

ChainCompress зберігає CID, хеші файлів, параметри стиснення та виміряний SSIM. Смартконтракт розраховує плату за кількістю байтів і тарифом, веде стан угоди та зараховує виплату провайдеру. Оракул реєструє підтверджені метадані й версію моделі.

## Запроєктований сценарій роботи

- **ЛР № 1 завершено.** Спроєктовано контракти, ролі та конвеєр стиснення. Підготовлено ноутбук для аналізу DIV2K.
- **ЛР № 2 завершено.** Реалізовано три контракти, IPFS, заглушку оракула, перевірку цілісності й CI. Підтверджено наскрізний сценарій у Sepolia.
- **ЛР № 3.** HGB вибирає конфігурацію стиснення, оракул перевіряє фактичний SSIM, а FastAPI приймає підписані запити. React відображає стиснення, угоди, аудит, сповіщення й моніторинг. Наскрізний сценарій пройдено з розширенням MetaMask на Anvil і Kubo. [Підтверджені транзакції та результати](docs/lr3/web.md#приймальний-прогін-із-metamask)

## Оцінювання

У репетиції Anvil реєстрація файла та створення угоди використали **444 714 gas**, у Sepolia — **1 758 990 gas**. Ціль N08 у 450 000 gas виконано в Anvil, у Sepolia перевищено. Два історичні експерименти оптимізації збережено окремо від порівняння мереж. [Аналіз газу](docs/lr2/gas-analysis.md) · [Результати Sepolia](docs/lr2/sepolia-deployment.md)

## Первинний аналіз даних

[Ноутбук DIV2K](notebooks/div2k_analysis.ipynb) містить 24 000 вимірювань на 2 000 фрагментах. JPEG із якістю 85 досяг SSIM ≥ 0,95 у 1 766 випадках, повний перебір 12 конфігурацій — у 2 000. На спільній підмножині повний перебір зменшив сумарний розмір на 46,53 %.

## Структура репозиторію

| Каталог | Призначення |
|---|---|
| `contracts/` | `ModelAudit` — версії моделей та аудит, `FileRegistry` — метадані, `StorageDeal` — оплата та угоди |
| `oracle/` | Оракул, IPFS, перевірка SHA-256, розгортання та сценарії |
| `ml/`, `backend/` | Підготовка даних, моделі, локальний FastAPI й авторизація запитів гаманцем |
| `web/` | React, Vite, ethers і тести вебінтерфейсу |
| `tests/` | Solidity-тести, fuzz, інваріанти, тести Python і правил CI |
| `script/`, `security/` | Установлення залежностей, перевірки, відтворення графіків і середовище Slither |
| `notebooks/`, `docs/lr2/` | Аналіз ЛР № 1, документація й експериментальні докази ЛР № 2 |

## Локальний API ЛР № 3

[Інструкція для передачі проєкту й початку ЛР № 4](docs/lr3/HANDOFF.md)

Після `forge build` встановіть `backend/requirements.txt` в окреме середовище Python 3.12 і запустіть `python -m backend.server`. Сервер піднімає локальні вузли й після перевірки SHA-256 завантажує готовий артефакт HGB з `ml/artifacts/`. Навчальний набір для запуску API не потрібен. Swagger UI доступний на `http://127.0.0.1:8000/docs`. [Налаштування тестового ключа, запуск і приклади запитів](docs/lr3/api.md)

## Вебінтерфейс ЛР № 3

Модель `lr3-hgb-v1` підтримує однокадрові зображення рівно 192×192 пікселі. Застосунок зберігає вихідні розміри зображення, а файли іншого розміру відхиляє. [Картка моделі](docs/lr3/model-card-hgb.md#межі-використання)

Залиште API запущеним. У другому терміналі Git Bash відкрийте `web/` і виконайте команди нижче. Vite бере ABI трьох контрактів з артефактів `forge build`.

```bash
cd web
npm ci
npm test
npm run build
npm run dev
```

Відкрийте [ChainCompress](http://127.0.0.1:5173/). Для підпису й операцій з угодами підключіть локальний тестовий гаманець до Anvil (31337). [Кроки перевірки в MetaMask і знімки екранів](docs/lr3/web.md)

## Блокчейн-частина

### Середовище і тести

Потрібні Git Bash, Foundry 1.3.1, Python 3.12 та Kubo 0.36.0. Використано Solidity 0.8.30, EVM Prague, OpenZeppelin Contracts 5.4.0, forge-std 1.9.7 і web3.py. Залежності закріплено. [Налаштування Windows](docs/lr2/environment-setup.md)

```bash
bash script/install-dependencies.sh
python -m venv .venv
source .venv/Scripts/activate
python -m pip install --only-binary=:all: -r oracle/requirements.txt
forge build
bash script/ci-foundry.sh
python -m unittest discover -s tests/python -v
python -m unittest discover -s tests/ci -v
```

### Статичний аналіз

Slither 0.11.6 працює в окремому середовищі. [Аналіз і відтворення](docs/lr2/security-analysis.md)

```bash
python -m venv .venv-security
source .venv-security/Scripts/activate
python -m pip install --only-binary=:all: -r security/requirements.txt
bash script/ci-slither.sh
```

Для повторного запуску вкажіть новий каталог звітів як аргумент `ci-slither.sh`. Перед локальною демонстрацією знову активуйте `.venv`.

### Локальна демонстрація

За наявності Anvil і Kubo у `PATH` виконайте наскрізну репетицію. Команда запускає власні локальні вузли, реєструє модель і файл, виконує угоду, перевіряє виплату, аудит, підміну файла та відновлення сценарію.

```bash
source .venv/Scripts/activate
forge build
mkdir -p .chaincompress-local
run_dir=$(mktemp -d .chaincompress-local/rehearsal.XXXXXX)
python -m oracle.rehearse_sepolia --evidence-dir "$run_dir/evidence"
```

[Перевірка цілісності й окремі команди](docs/lr2/ipfs-oracle-implementation.md) · [Відтворення газових вимірювань](docs/lr2/gas-analysis.md#відтворення-в-windows-git-bash)

### GitHub Actions

[Workflow](.github/workflows/ci.yml) запускає Solidity-тести, контроль покриття, Slither і два набори Python-тестів на `push`, `pull_request` та вручну. [Результати й артефакти](docs/lr2/ci-cd.md)

### Розгортання в Sepolia

У Sepolia (chain ID `11155111`) підтверджено **11 успішних транзакцій**. Угода № 1 завершена, виплату й аудит підтверджено. Etherscan показує Exact Match для трьох контрактів.

| Контракт | Верифікована адреса |
|---|---|
| `ModelAudit` | [`0x63875cf531cAdF2F7fd1B2d23b61BEDEbde6e044`](https://sepolia.etherscan.io/address/0x63875cf531cAdF2F7fd1B2d23b61BEDEbde6e044#code) |
| `FileRegistry` | [`0x8d367f71024eD7d8Fc4072570B062bFcb9Eb2656`](https://sepolia.etherscan.io/address/0x8d367f71024eD7d8Fc4072570B062bFcb9Eb2656#code) |
| `StorageDeal` | [`0x50A35E48999FB8cC0c9B1035d0c7Bed410A908EA`](https://sepolia.etherscan.io/address/0x50A35E48999FB8cC0c9B1035d0c7Bed410A908EA#code) |

[Квитанції, результати та межі демонстрації](docs/lr2/sepolia-deployment.md) · [Налаштування гаманців](docs/lr2/sepolia-setup.ru.md) · [Індекс архівних матеріалів](docs/lr2/evidence/archived-materials.md)

## ЛР № 4 — експерименти та аналіз результатів

[План](docs/lr4/PLAN.md) · [Результати та обмеження](docs/lr4/RESULTS.md) · [Сирі вимірювання](docs/lr4/results/) · [17 графіків і докази інтерфейсу](docs/lr4/figures/)

У гілці `lab4` збережено реалізацію ЛР № 1–3; додано відтворювані експерименти. HGB пройшла поріг SSIM ≥ 0,95 на 300/300 тестових фрагментах. На 261 спільному прийнятому прикладі економія сумарних байтів проти JPEG85 — 41,48 % (95 % ДІ 38,20–44,63 %). N08 виконано локально; у Sepolia перевищено. За 1550 HTTP-запитів у 20 хвилях конкурентного навантаження успішно зареєстровано 22, інші 1528 отримали відповідь про зайнятість. Це обмеження наявного глобального блокування, а не продуктивність консенсусу Ethereum.

### Відтворення в Windows Git Bash

Після налаштування Foundry/Kubo і встановлення залежностей як вище, додайте власний DIV2K CSV (24 000 рядків) та офіційний validation HR ZIP до `data/processed/div2k_measurements.csv` та `data/raw/DIV2K_valid_HR.zip` відповідно. CSV та ZIP не публікуються. Запустіть з кореня:
```bash
git checkout lab4
python -m pip install -r experiments/lr4/requirements.txt
export OMP_NUM_THREADS=1
export OPENBLAS_NUM_THREADS=1
forge build
python -m experiments.lr4.ml_experiments
python -m experiments.lr4.image_experiments
python -m experiments.lr4.network_experiments
python -m experiments.lr4.figures
```
Для Linux/WSL використовуйте `source .venv/bin/activate`; інші команди однакові. Скрипти мережевих експериментів запускають окремі тимчасові локальні вузли Anvil/Kubo. Не спрямовуйте їх на Mainnet. Для UI — штатний API і Vite; скрипт `ui_capture.py` є додатковим тестом через тестовий EIP-1193 bridge і потребує Chromium/Playwright.

Sepolia: `experiments/lr4/sepolia.py` тільки за явним дозволом; див. параметри скрипта. Зберігайте лише тестовий ключ та RPC у локальному середовищі, не в Git. Публікуються квитанції та адреси, не приватні ключі. Повторний запуск потребує test ETH; існуючі квитанції достатні для перевірки звіту.
