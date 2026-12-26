# Передача ChainCompress для ЛР № 4

Тимофію, базова гілка — `lab3-integration`. У ній зібрано наскрізний сценарій ЛР № 3 з ML, оракулом, API та інтерфейсом. Для ЛР № 4 створіть окрему гілку після перевірки чистого клону.

## Запуск у Windows Git Bash

Потрібні Git Bash, Python 3.12, Foundry 1.3.1 (`forge`, `cast`, `anvil`), IPFS Kubo 0.36.0 (`ipfs`) і Node.js 22.12 або новіший. Для сценарію з гаманцем потрібне розширення MetaMask.

У першому терміналі:

```bash
git clone --branch lab3-integration https://github.com/frien9zone/Chaincompress.git
cd Chaincompress
git rev-parse HEAD
bash script/install-dependencies.sh
forge build
sha256sum --check ml/artifacts/SHA256SUMS

python -m venv .chaincompress-local/lr3-venv
source .chaincompress-local/lr3-venv/Scripts/activate
python -m pip install --only-binary=:all: -r backend/requirements.txt
python -m pip check

export CHAINCOMPRESS_ORACLE_PRIVATE_KEY="$(cast wallet private-key "$(printf 'test %.0s' {1..11})junk" 1)"
python -m backend.server
```

Команда `cast` обчислює стандартний демонстраційний ключ Anvil лише для цього сеансу. Сервер запускає локальний Anvil (31337) та offline-Kubo, розгортає контракти й реєструє HGB. Для демонстрації достатньо артефактів із репозиторію та тестових акаунтів Anvil. Коли завершите, зупиніть сервер через `Ctrl+C` і виконайте `unset CHAINCOMPRESS_ORACLE_PRIVATE_KEY`. [API та приклади](api.md)

У другому терміналі, з кореня того самого клону:

```bash
cd web
npm ci
npm test
npm run build
npm run dev
```

Відкрийте [вебінтерфейс](http://127.0.0.1:5173/) і [Swagger](http://127.0.0.1:8000/docs). Перевірте, що [`/health`](http://127.0.0.1:8000/health) повертає `ready: true`, а [`/model`](http://127.0.0.1:8000/model) — активну `lr3-hgb-v1` і локальний `rpcUrl`. Використайте цей URL у MetaMask із chain ID 31337. Для першого запиту завантажте `oracle/fixtures/original.png` і залиште SSIM 0,95. Потім створіть угоду, перевірте її стан та SHA-256 завантаженого файла. [Ручний сценарій і квитанції ЛР № 3](web.md)

## Компоненти і потік даних

```text
React + MetaMask ── EIP-712, зображення ── FastAPI ── оракул Python ── HGB
      │                                                      ├── Kubo: байти та CID
      │                                                      └── FileRegistry: хеші, CID, SSIM
      └── підписані транзакції угод ── StorageDeal                  └── ModelAudit: версії й аудит
```

React отримує параметри підпису з API. FastAPI перевіряє підпис, nonce і строк дії. Оракул ранжує налаштування JPEG, WebP та AVIF, кодує зображення і звіряє фактичний SSIM після декодування. Стиснені байти зберігаються в Kubo, `FileRegistry` містить метадані, а `ModelAudit` — хеш версії та записи аудиту. Метадані дозволяють звірити скачаний файл за SHA-256. Власник і провайдер підписують дії з `StorageDeal` власними локальними гаманцями. [Інтеграція та відновлення](oracle-integration.md)

## Артефакти та базові перевірки

- `ml/artifacts/lr3-hgb-v1.joblib` — модель сервісу. `ml/artifacts/lr3-ridge-v1.joblib` — базова регресійна модель для порівняння. Контрольні суми обох зберігаються в `ml/artifacts/SHA256SUMS`. Десеріалізуйте лише довірені та перевірені `joblib`. [Картка HGB](model-card-hgb.md), [вибір моделей](results/selection.json)
- `docs/lr3/results/data-manifest.json` фіксує поділ, ознаки й контрольні суми даних. Для повтору ML-оцінювання відтворіть `data/processed/lr3/` за планом підготовки, звірте маніфест, скопіюйте обидва перевірені `joblib` до локального `data/models/lr3/` і виконайте `python -m ml.evaluate`. Оцінювання перезаписує файли результатів, тому для повтору використовуйте окрему робочу копію. [Підготовка даних](PLAN.md#запуск-з-кореня-в-git-bash), [метрики Test](ml-evaluation.md)
- У середовищі ЛР № 3 виконайте `python -m unittest discover -s tests/ml -v` та `python -m unittest discover -s tests/backend -v`. Реальний HTTP-тест із власними Anvil і Kubo запускається з `CHAINCOMPRESS_TEST_LIVE=1` і тим самим стандартним тестовим ключем оракула. Для Forge використайте `bash script/ci-foundry.sh` з активованим Python. [Підсумкові перевірки](PLAN.md#підсумкова-самоперевірка-за-методичкою)

## Обмеження та початок ЛР № 4

- Поточна модель приймає однокадрові PNG, JPEG, WebP або AVIF розміром рівно 192×192, до 8 МіБ. Якість за межами цього розміру потребує окремого оцінювання. Прогноз SSIM перевіряється фактичним кодуванням. Аудитор у записаному сценарії підтвердив наявний SSIM без незалежного перерахунку.
- Локальні сервіси прив’язані до loopback. Після нового стандартного запуску Anvil і Kubo мають новий стан. Доступність у публічній IPFS-мережі потребує окремої інфраструктури. Хеші з ручного прогону належать його локальній мережі. Ціль N08 пройшла в Anvil, історичний результат Sepolia — FAIL. [Вимірювання](oracle-integration.md#парне-порівняння-hgb-і-jpeg-85), [Sepolia ЛР № 2](../lr2/sepolia-deployment.md)
- Існуючий GitHub Actions workflow охоплює Solidity, статичний аналіз, оракул ЛР № 2 і правила CI. Для змін ЛР № 4 також запускайте локальні набори ML, API та frontend.
- Після перевірки зафіксуйте SHA бази й виконайте `git switch -c lab4`. Уточніть критерії чинної методички ЛР № 4 і складіть план змін. Збережіть сумісність із EIP-712, SHA-256, ABI контрактів і ролями. Нові сценарії перевіряйте в окремому локальному Anvil. Правила публічних транзакцій і роботи з обліковими даними наведено в [AGENTS.md](../../AGENTS.md).
