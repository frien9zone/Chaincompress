# Середовище розробки ChainCompress для ЛР № 2

Каркас Foundry перевірено 30.11.2026 у Windows x64 та Git Bash 5.3.9 в локальній гілці `lab2-blockchain`. Гілку створено від `a9ede1d`. Матеріали першого етапу залишилися в робочому дереві.

## Інструменти та залежності

| Компонент | Версія | Зафіксована ревізія |
| --- | --- | --- |
| Forge, Cast, Anvil | `1.3.1-v1.3.1` | `08d3a4ad4d78b62bcb897350803bf96fc2cf6cc9` |
| Solidity | `0.8.30` | `0.8.30+commit.73712a01` у метаданих скомпільованого тесту |
| OpenZeppelin Contracts | `v5.4.0` | `c64a1edb67b6e3f4a15cca8909c9482ad33a02b0` |
| forge-std | `v1.9.7` | `77041d2ce690e692d6e03cc812b57d1ddaa4d505` |

Forge, Cast і Anvil встановлено з офіційного `foundry_v1.3.1_win32_amd64.zip` у `%LOCALAPPDATA%\Programs\Foundry\1.3.1\bin`. SHA-256 архіву збігся з опублікованим значенням `b12f1ebb7b0f4e1eb84f9bf169496d7dcf68fb781532aaeb1daf199eed399084`. Каталог додано до користувацького PATH зі збереженням попередніх записів і типу значення в реєстрі. Права адміністратора для встановлення в профіль користувача не потрібні. [Офіційний реліз](https://github.com/foundry-rs/foundry/releases/tag/v1.3.1), [контрольна сума архіву](https://github.com/foundry-rs/foundry/releases/expanded_assets/v1.3.1).

Forge завантажив компілятор під час першої збірки. SHA-256 виконуваного файлу в кеші `%APPDATA%\svm\0.8.30\solc-0.8.30` збігся з офіційним значенням `ccbd3ed44d5fbd26fe039702d403421f1212d2e8752e3cbe3bfd074986911586`. Сумісність OpenZeppelin 5.4.0 і стабільного forge-std 1.9.7 з Foundry 1.3.1 підтверджено збіркою та тестом. [Індекс компіляторів Solidity](https://binaries.soliditylang.org/windows-amd64/list.json), [реліз OpenZeppelin](https://github.com/OpenZeppelin/openzeppelin-contracts/releases/tag/v5.4.0), [реліз forge-std](https://github.com/foundry-rs/forge-std/releases/tag/v1.9.7).

## Структура каркаса

```text
Chaincompress/
├── .gitattributes
├── .gitignore
├── foundry.toml
├── remappings.txt
├── contracts/
│   └── .gitkeep
├── tests/
│   ├── .gitkeep
│   └── FoundrySmoke.t.sol
├── script/
│   └── install-dependencies.sh
├── lib/
│   ├── .gitkeep
│   ├── openzeppelin-contracts/
│   └── forge-std/
└── docs/lr2/
    ├── PLAN.md
    ├── architecture-changes.md
    └── environment-setup.md
```

Скрипт встановлення клонує офіційні теги в `lib/` і перевіряє коміти за повними SHA. Повторний запуск перевіряє наявні локальні копії. Якщо ревізія відрізняється або в копії є правки, скрипт зупиняється та показує шлях. Каталоги залежностей і результати збірки ігноруються Git. LF закріплено для Solidity і Bash-скриптів.

Smoke-тест створює службовий контракт на базі OpenZeppelin `AccessControl` у тестовому файлі та через forge-std перевіряє, кому належить `DEFAULT_ADMIN_ROLE`. Виробничі контракти належать до наступного етапу.

## Налаштування компілятора

| Параметр | Значення |
| --- | --- |
| Компілятор | `solc = "0.8.30"`, `auto_detect_solc = false` |
| Цільова версія EVM | `evm_version = "prague"` |
| Оптимізатор | `optimizer = true`, `optimizer_runs = 200` |
| Конвеєр компіляції | `via_ir = false` |
| Каталоги | `src = "contracts"`, `test = "tests"`, `script = "script"`, `libs = ["lib"]` |
| Збірка й кеш | `out = "out"`, `cache_path = "cache"` |
| Імпорти | `auto_detect_remappings = false`, явні правила у `remappings.txt` |

Ці параметри використовуються як вихідна конфігурація для порівняння газу. Значення з `forge config --json` звірено з `foundry.toml`.

## Відтворення в Windows Git Bash

Завантажити Windows x64 ZIP з офіційного релізу. У каталозі з архівом звірити його хеш, розпакувати виконувані файли в зазначений вище каталог і додати цей каталог через налаштування змінних середовища поточного користувача.

```bash
printf '%s  %s\n' \
  b12f1ebb7b0f4e1eb84f9bf169496d7dcf68fb781532aaeb1daf199eed399084 \
  foundry_v1.3.1_win32_amd64.zip | sha256sum --check
```

У новому Git Bash із кореня ChainCompress виконати такі команди. Для першого запуску потрібен мережевий доступ до офіційних репозиторіїв залежностей і дистрибутива Solidity.

```bash
forge --version
cast --version
anvil --version
bash script/install-dependencies.sh
forge config --json
forge build
forge test -vv
forge fmt --check
git diff --check
git status --short
```

Для перевірки RPC у першому терміналі запустити Anvil. Якщо порт 8545 зайнятий, указати вільний порт у кожній команді перевірки.

```bash
anvil --host 127.0.0.1 --port 8545 --chain-id 31337 --hardfork prague --accounts 0 --quiet
```

У другому Git Bash надіслати запити читання. Після перевірки зупинити Anvil через Ctrl+C у першому терміналі.

```bash
cast rpc web3_clientVersion --rpc-url http://127.0.0.1:8545
cast rpc eth_chainId --rpc-url http://127.0.0.1:8545
cast rpc eth_blockNumber --rpc-url http://127.0.0.1:8545
```

## Фактичні результати

| Команда | Результат |
| --- | --- |
| `forge --version`, `cast --version`, `anvil --version` | Усі три виконано в Git Bash. Кожна вивела `1.3.1-v1.3.1` і коміт `08d3a4ad4d78b62bcb897350803bf96fc2cf6cc9`. |
| `bash -n script/install-dependencies.sh`, `bash script/install-dependencies.sh` | Синтаксис перевірено. Обидві залежності встановлено та повторно звірено за SHA. |
| `forge build` | `Compiling 25 files with Solc 0.8.30`. `Solc 0.8.30 finished in 2.63s`. `Compiler run successful!`. Повторна збірка в профілі користувача використала кеш. Обидві збірки в профілі завершилися з кодом 0. |
| `forge test -vv` | `[PASS] testOpenZeppelinAccessControl()`. 1 успішний тест, 0 невдалих, 0 пропущених. |
| `forge fmt --check` | Код 0, повідомлень немає. |
| `git diff --check` | Код 0, повідомлень немає. |
| `git status --short` | `.gitignore` змінено. Нові файли каркаса й документація позначені `??`, як і вихідні невідстежувані матеріали етапу 1. Змін, підготовлених до коміту, немає. |

Фактичний сеанс Cast через локальний Anvil на виділеному вільному порту:

```text
Anvil PID=10464 RPC=http://127.0.0.1:56442
cast rpc web3_clientVersion: "anvil/v1.3.1"
cast rpc eth_chainId: "0x7a69"
cast rpc eth_blockNumber: "0x0"
Anvil PID=10464 stopped: True
```

## Виявлені проблеми

- Ізольований запуск `git ls-remote` не мав доступу до GitHub. Залежності та компілятор завантажено під час окремого запуску з дозволеним мережевим доступом. Наступні перевірки використали локальні копії.
- Під час першої збірки Forge повідомив `failed to read cache file` для `.foundry/cache/signatures` і завершився з кодом 0. Повторний запуск в ізольованому процесі повернув `Failed to get cache_dir to generate local signatures`. Остаточний запуск `forge build`, `forge test -vv` та `forge fmt --check` виконано в профілі користувача з доступом до цього кешу. Усі три команди пройшли.
- Раніше відкриті процеси можуть успадковувати попереднє значення PATH. Відкрити новий Git Bash. Якщо у вбудованому терміналі VS Code команди все ще відсутні, повністю закрити VS Code і відкрити його знову.
