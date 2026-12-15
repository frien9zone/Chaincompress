# Автоматичні перевірки ChainCompress

Лабораторна робота № 2, етап 8 · ХНУРЕ, ПЗПІ-23-9 · 01.12.2026.

## Мета та стан

Автоматизовано перевірки збірки, тестів, покриття й статичного аналізу. Публікація гілки `lab2-blockchain` запустила CI на коміті `c4fbf2237ded97b799ea8402a8c2d5bc05e5b9c4`. 1 грудня 2026 року всі три jobs і завантаження артефактів завершилися успішно. **Друге додаткове завдання виконано.** [Опублікована гілка](https://github.com/frien9zone/Chaincompress/tree/lab2-blockchain), [запуск GitHub Actions](https://github.com/frien9zone/Chaincompress/actions/runs/46710886280).

## Workflow

[Workflow](../../.github/workflows/ci.yml) запускається на `push` у кожну гілку, на `pull_request` і за `workflow_dispatch`. Один push з кількома комітами перевіряє нову вершину гілки. Новіший запуск для тієї самої події і ref скасовує попередній. Усі jobs використовують `ubuntu-24.04`, Bash та право `contents: read`. Checkout не залишає облікові дані в Git-конфігурації. Для pull request використовуються звичайна подія та її права. Для першої перевірки достатньо погодженого push гілки. Ручний запуск GitHub доступний, коли workflow є на гілці за замовчуванням. [Події GitHub Actions](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_dispatch).

| Job | Що виконує | Ліміт |
| --- | --- | --- |
| `solidity` | Встановлює Solidity-бібліотеки, перевіряє формат, збирає проєкт, запускає Forge-тести, формує звіти покриття та газу, застосовує пороги покриття. | 15 хвилин |
| `security` | Встановлює Slither з `security/requirements.txt`, аналізує проєкт і перевіряє фактичний JSON відносно розібраних зауважень. | 15 хвилин |
| `python` | Встановлює `oracle/requirements.txt`, перевіряє залежності та запускає окремо тести оракула і тести правил CI. | 10 хвилин |

### Середовище і фіксація версій

CI використовує Python 3.12 та Foundry 1.3.1. `foundry.toml` задає Solidity 0.8.30, Prague, `optimizer_runs = 200` і `via_ir = false`. Скрипт установлення фіксує OpenZeppelin Contracts 5.4.0 і forge-std 1.9.7 за їхніми комітами. Файл має LF і викликається як `bash script/install-dependencies.sh`, тому виконуваний біт не потрібен. Окремі requirements-файли фіксують Python-залежності оракула та аналізатора, включно зі Slither 0.11.6 і crytic-compile 0.4.2.

| Action | Реліз або ref | Перевірений SHA |
| --- | --- | --- |
| [actions/checkout](https://github.com/actions/checkout/releases/tag/v6.0.3) | v6.0.3 | `df4cb1c069e1874edd31b4311f1884172cec0e10` |
| [actions/setup-python](https://github.com/actions/setup-python/releases/tag/v6.2.0) | v6.2.0 | `a309ff8b426b58ec0e2a45f0f869d46889d02405` |
| [foundry-rs/foundry-toolchain](https://github.com/foundry-rs/foundry-toolchain) | v1 на момент звірки | `dba66c27052e63476d886f22216e119ba7e615bf` |
| [actions/upload-artifact](https://github.com/actions/upload-artifact/releases/tag/v6.0.0) | v6.0.0 | `b7c566a772e6b6bfb58ed0dc250532a479d7789f` |

SHA звірено через `git ls-remote` з офіційними Git-репозиторіями. Для анотованого тега checkout взято SHA коміту після розкриття тега. [Вихід Git](evidence/ci/action-refs.txt).

## Тести й контроль покриття

`ci-foundry.sh` виконує `forge --version`, `forge fmt --check`, `forge build`, `forge test -vv`, два запуски coverage для тексту й LCOV та `forge test --gas-report`. Fuzz має 256 генерацій на тест і seed `0x434841494e434f4d5052455353`. Stateful-інваріанти мають 128 запусків глибиною 64 і перевірку на revert. Bash використовує `pipefail`, тож `tee` зберігає лог і передає неуспішний статус команди.

`check_coverage.py` читає `LF`, `LH`, `BRF`, `BRH` тільки для трьох відомих шляхів у `contracts/`. Можна використовувати відносні шляхи або абсолютні шляхи від кореня checkout. Для звіту, створеного в іншому checkout, використовується `--source-root`. Рахуються `ΣLH / ΣLF` і `ΣBRH / ΣBRF`. Мінімум для кожного показника — 85 %. Відсутній файл, неповний чи дубльований запис, некоректні лічильники та нульові знаменники завершують перевірку з кодом 2. Звіт нижче порога завершується з кодом 1.

Тести оракула читають локальні JPEG і PNG, перевіряють підмінені байти й обчислюють SSIM. Недоступність Kubo перевіряється реальним HTTP-клієнтом на локальному сокеті без демона. Моки IPFS відсутні. Повна демонстрація з Anvil та Kubo запускається окремо за інструкціями README. Обов’язкові jobs не потребують публічного RPC, ключів, платних сервісів або локального демона IPFS.

## Статичний аналіз

Slither запускається в тій самій області, що на етапах 6 і 7. Він збирає Foundry-проєкт, аналізує три виробничі контракти разом з імпортами і зберігає повідомлення поза `lib`, `tests` та `script`. Застосовано `--exclude-dependencies`, фільтр шляхів і стандартний набір детекторів. `--fail-none` передає рішення про блокування скрипту CI. Перевіряються як код процесу, так і коректний JSON з `success: true`, `error: null` та списком детекторів. Помилка запуску, збірки або аналізатора завершує job неуспішно.

Базою є [розібраний звіт після оптимізацій](evidence/gas/slither-after.json). Ідентичність повідомлення визначається детектором, Impact, Confidence, типами й відносними шляхами елементів, контрактом, сигнатурою функції та нормалізованими виразами. Номери рядків та внутрішній ID Slither не беруться до порівняння. Кожний екземпляр базового зауваження враховується окремо. Правила блокують будь-які High і Medium та нові Low, зокрема додатковий екземпляр уже відомого Low. Нові Informational і Optimization позначаються для розбору. Зміни базового звіту потребують окремої перевірки в код-рев’ю.

## Артефакти і підсумок

Кожен job додає короткий стан до GitHub Actions Job Summary. Звіти зберігаються 30 днів. Після помилки job робить спробу завантажити наявну діагностику. Скасований job пропускає завантаження. Відсутність файлів для завантаження завершує крок з помилкою. Наявність артефакта не змінює статус попередньої перевірки.

| Артефакт | Вміст |
| --- | --- |
| `solidity-checks` | Версії, бібліотеки, форматування, збірка, Forge-тести, текст покриття, LCOV, перевірка порогів і звіт газу. |
| `static-analysis` | Установлення і версії, вихід Slither, JSON, результат застосування політики. |
| `python-checks` | Версія Python, встановлення та перевірка залежностей, окремі логи двох наборів тестів. |

## Локальна перевірка

| Перевірка | Результат | Доказ |
| --- | --- | --- |
| Forge 1.3.1 | Формат, збірка, обидва звіти покриття й звіт газу пройшли. 61 тест із 61, без помилок і пропусків. | [Forge](evidence/ci/solidity) |
| Пороги | `ModelAudit` 24/24 рядків і 5/5 гілок, `FileRegistry` 77/77 і 16/16, `StorageDeal` 55/55 і 14/14. Разом 156/156 і 35/35. Обидва пороги виконано. Forge зберіг відомі попередження прив’язок AST. | [Результат](evidence/ci/solidity/coverage-check.txt), [LCOV (архів)](evidence/archived-materials.md) |
| Slither | 4 Low щодо дедлайнів і 1 Informational щодо виплати. Усі збігаються з базою. Блокувальних зауважень немає. | [JSON (архів)](evidence/archived-materials.md), [політика](evidence/ci/security/slither-check.txt) |
| Python 3.12.16 | Пройшли 9 тестів оракула і 17 тестів правил CI. Окремо підтверджено коди помилок, наприклад для нестачі рядків або гілок, неповного LCOV, нового Low, High, Medium та невдалого аналізатора. | [Тести оракула](evidence/ci/python/python-oracle.txt), [тести правил](evidence/ci/python/python-ci.txt) |
| Workflow та встановлення | actionlint 1.7.7 не виявив помилок. Під час чистого встановлення на Windows Git Bash одержано очікувані SHA двох Solidity-бібліотек. Bash перевірено окремо. | [actionlint](evidence/ci/actionlint.txt), [встановлення](evidence/ci/clean-dependency-install.txt), [перевірка Bash](evidence/ci/bash-validation.txt) |
| Збереження стану | SHA-256 трьох контрактів, `foundry.toml`, ноутбука, початкового звіту газу та трьох DOCX збігаються з етапом 7. | [Хеші](evidence/ci/protected-files.txt), [Git](evidence/ci/git-checks.txt) |

Перед публікацією Linux-сумісність перевірили за метаданими wheels для CPython 3.12.16. Перший кросплатформний виклик `pip` на Windows застосував маркер Windows до транзитивної залежності `pywin32`. Окремий параметр цільової версії `3.12` означав для цієї команди `3.12.0`, яку crytic-compile виключає. Після уточнення версії перевірено wheels та їхні залежності за Linux-маркерами з `METADATA`. Серверний запуск згодом підтвердив фактичне встановлення залежностей і виконання трьох jobs на Ubuntu. [Метадані](evidence/ci/linux-wheel-metadata.txt), [маркер Windows](evidence/ci/windows-pip-cross-marker.txt), [перевірка версії Python](evidence/ci/portable-pip-python-patch.txt).

## Результати GitHub Actions

| Job | Статус | Підтверджений результат |
| --- | --- | --- |
| [Solidity tests and coverage](https://github.com/frien9zone/Chaincompress/actions/runs/46710886280/job/142869713409) | Success | 61 із 61, без помилок і пропусків. Поріг 85 % пройдено для 156/156 рядків і 35/35 гілок. Звіт газу створено. |
| [Slither static analysis](https://github.com/frien9zone/Chaincompress/actions/runs/46710886280/job/142869712736) | Success | 0 High, 0 Medium, 4 Low, 1 Informational. Усі п’ять повідомлень відповідають розібраному звіту. |
| [Oracle and CI policy tests](https://github.com/frien9zone/Chaincompress/actions/runs/46710886280/job/142869713462) | Success | 9 із 9 тестів оракула та 17 із 17 тестів правил CI. |

GitHub зареєстрував три артефакти. `solidity-checks` має ID `15521901750` і розмір 17 916 байтів, `static-analysis` — `15521296857` і 9 008 байтів, `python-checks` — `15521466177` і 3 816 байтів. Стан, SHA коміту, кроки jobs і дайджести архівів збережено за відповідями API. Показники взято з журналів відповідних jobs. [Метадані запуску](evidence/ci/github-actions-46710886280.json), [витяги з журналів](evidence/ci/github-actions-46710886280-logs.txt).

### Скриншоти для звіту

1. Відкрити [сторінку запуску](https://github.com/frien9zone/Chaincompress/actions/runs/46710886280). На скриншоті підсумку показати SHA, три успішні jobs і список артефактів.
2. У job **Solidity tests and coverage** розгорнути **Build, test and check coverage**. Зберегти фрагмент із `61 tests passed`, підсумком `156/156` і `35/35` та підтвердженням порога.
3. У job **Slither static analysis** розгорнути **Analyze contracts and check findings**. Показати п’ять повідомлень і рядок `PASS: no blocking Slither findings`.
4. У job **Oracle and CI policy tests** розгорнути **Test oracle and CI policies**. Показати підсумки обох Python-наборів. Артефакти для звіту можна завантажити з підсумку запуску в межах строку зберігання.

## Відтворення в Windows Git Bash

Використати підготовлені Foundry, `.venv` та `.venv-security`. Кожен Slither-запуск потребує нового каталогу, щоб не використати старий JSON. Для Linux активаційні шляхи мають форму `.venv/bin/activate` та `.venv-security/bin/activate`. Скрипти решти команд збігаються.

```bash
mkdir -p ci-artifacts
run_dir=$(mktemp -d ci-artifacts/local.XXXXXX)
(
  set -e
  source .venv/Scripts/activate
  bash script/ci-foundry.sh "$run_dir/solidity"
  python -m unittest discover -s tests/python -v
  python -m unittest discover -s tests/ci -v
)
(
  set -e
  source .venv-security/Scripts/activate
  bash script/ci-slither.sh "$run_dir/security"
)
for check in script/install-dependencies.sh script/ci-foundry.sh script/ci-slither.sh; do
  bash -n "$check"
done
actionlint .github/workflows/ci.yml
git diff --check
git status --short --branch
```

Для нового середовища команди встановлення Python-залежностей наведено у [README](../../README.md#середовище-і-тести).

## Підготовка публікації

[Маніфест](evidence/ci/publication-files.txt) перелічує 248 файлів першої публікації ЛР № 2. [Локальна перевірка](evidence/ci/publication-audit.txt) містить обсяг, найбільші файли й результат пошуку характерних ознак секретів за шляхами й вмістом. Перед публікацією повторно перевірено фактичний індекс. Локальні конфігурації та віртуальні середовища, IPFS, тимчасові файли Anvil, компіляції, кеші й `data/` ігноруються. Збережені звіти та графіки належать до матеріалів ЛР № 2.

Три DOCX в `labs/` залишено локально. Деякі посилання попередніх етапів звертаються до цих локальних джерел. `.env.example` містить лише шаблони та адреси localhost. У копії діагностичного журналу Slither замінено п’ять згадок локального профілю Windows, оригінал збережено поза Git. Для конкретних історичних патчів і журналів атрибути Git зберігають пробіли в рядках контексту unified diff і кінцеві порожні рядки.

Для першої публікації гілки `lab2-blockchain` за погодженням виконано наступні команди.

```bash
git status --short --branch
cat docs/lr2/evidence/ci/publication-files.txt
git --literal-pathspecs add --pathspec-from-file=docs/lr2/evidence/ci/publication-files.txt
git diff --cached --stat
git diff --cached --check
git commit -m "feat: implement ChainCompress blockchain layer and CI"
git push -u origin lab2-blockchain
```
