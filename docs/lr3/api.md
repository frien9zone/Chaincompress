# Локальний API ChainCompress

## Запуск у Windows Git Bash

Потрібні Python 3.12, Git, Foundry і Kubo на `PATH`. Готовий файл HGB входить до дерева проєкту. Перед перенесенням з іншого комп’ютера або завантаженням звірте SHA-256 `8c5224baf513c26b217aa5cb6645fd631eb7af8a38b0fbc479e1a24b82a75e29`. Сервер також перевіряє його перед десеріалізацією. Для запуску достатньо копії репозиторію з цим артефактом. [Артефакт](../../ml/artifacts/lr3-hgb-v1.joblib), [картка HGB](model-card-hgb.md)

```bash
python -m venv .chaincompress-local/lr3-venv
source .chaincompress-local/lr3-venv/Scripts/activate
python -m pip install --only-binary=:all: -r backend/requirements.txt
bash script/install-dependencies.sh
forge build
sha256sum ml/artifacts/lr3-hgb-v1.joblib
export CHAINCOMPRESS_ORACLE_PRIVATE_KEY="$(cast wallet private-key "$(printf 'test %.0s' {1..11})junk" 1)"
python -m backend.server
```

Команда `cast` бере ключ другого стандартного тестового облікового запису Anvil. Сервер піднімає окремий Anvil (31337), офлайн-Kubo та реєструє HGB. Натисніть `Ctrl+C` для зупинки і виконайте `unset CHAINCOMPRESS_ORACLE_PRIVATE_KEY`. [Swagger UI](http://127.0.0.1:8000/docs), [OpenAPI](http://127.0.0.1:8000/openapi.json)

За замовчуванням новий запуск піднімає нові вузли. Щоб перезапустити сервер зі збереженням запитів і транзакцій, підключіть його до **того самого** запущеного Anvil і Kubo. Передайте всі три параметри `--anvil-rpc http://127.0.0.1:<rpc> --ipfs-api http://127.0.0.1:<ipfs> --state-dir .chaincompress-local/<journal>` і збережіть цей каталог. Локальні CORS origins для Vite за замовчуванням — `http://localhost:5173` та `http://127.0.0.1:5173`. Інші локальні порти задаються `--cors-origin`.

## Ендпоінти

| Метод | Шлях | Результат |
|---|---|---|
| GET | `/health` | Готовність сервера, Anvil, оракула й Kubo, chain ID та адреса оракула. `503`, якщо залежність недоступна |
| GET | `/model` | Верифікований відбиток артефакту, активність із `ModelAudit`, валідаційна похибка, локальний `rpcUrl`, адреси контрактів і шаблон EIP-712 |
| POST | `/requests` | `multipart/form-data` із зображенням і підписом. `201` після нової реєстрації, `200` для повтору успішного запиту, `202` для стану обробки |
| GET | `/requests/{requestId}` | Поточний стан і збережений результат. `processing`, `registered`, `rejected` або `retryable` |
| GET | `/files/{fileId}` | Метадані безпосередньо з `FileRegistry`. SSIM за шкалою 0–10 000 |
| GET | `/files/{fileId}/content` | Закріплений файл із Kubo після звірки SHA-256 і розміру з контрактом |
| POST | `/files/{fileId}/integrity` | Поле `file`. Очікуваний і фактичний SHA-256, розміри та булеве `accepted` |
| GET | `/events` | Події з контрактів із блоком, індексом і хешем транзакції. `fromBlock`, `toBlock`, необов’язковий `fileId`, до 500 блоків за запит, `nextBlock` для продовження |

Фільтр `fileId` читає події, де `fileId` індексовано, зокрема `FileRegistered`, `QualityAudited` і `DealCreated`. Повний потік містить зміни моделі, оракула й станів угод. `amount` та `dealId` у подіях передаються десятковими рядками для точного читання в JavaScript. Статус проіндексованої реєстрації можна доповнити рішенням моделі через `/requests/{requestId}`, де `requestId` збігається з `fileId`.

Для майбутнього інтерфейсу `/model` повертає локальний RPC, chain ID і адреси контрактів. Після `forge build` використовуйте ABI з `out/`. Власник викликає `StorageDeal.createDeal` з `value = sizeBytes × rate`, призначений провайдер — `acceptDeal`. Після завершення строку будь-який акаунт може викликати `settleDeal`. Після прострочення неприйнятої угоди доступний `refundExpired`. `getDeal` і `credits` показують стан і баланс, а `withdraw` виплачує кредит підписанту. Для історії аудиту використовуйте `QualityAudited` з `/events` і `ModelAudit.getModel` для відбитка історичної версії. [Перемикання мережі в MetaMask](https://docs.metamask.com/metamask-connect/evm/reference/json-rpc-api/wallet_switchEthereumChain/)

## Запит із підписом гаманця

Для `lr3-hgb-v1` сервер приймає однокадрові PNG, JPEG, WebP і AVIF розміром рівно 192×192 пікселі та обсягом до 8 МіБ. Він перевіряє декодовані дані та зберігає вихідні розміри. Інші розміри повертають `422 unsupported_size`, кілька кадрів — `422 multiple_frames`. Обидві перевірки виконуються до виклику оракула та запису в блокчейн. `minSsim` у формі передається цілим числом від 0 до 10 000. У відповіді `/requests` SSIM повертається в діапазоні від 0 до 1.

`GET /model` дає домен і тип EIP-712. Підпис пов’язує власника, SHA-256 оригінальних байтів, поріг, версію моделі, nonce, строк дії, chain ID і `FileRegistry`. Salt зберігається в журналі цього екземпляра API. Після успішної перевірки nonce фіксується разом зі станом до виклику оракула. Той самий підпис може прочитати попередній результат у межах строку дії. Змінені дані або повторне використання nonce для іншого запиту відхиляються. [Специфікація EIP-712](https://eips.ethereum.org/EIPS/eip-712)

Приклад для браузера з підключеним локальним гаманцем і файлом `file`, уже вибраним користувачем:

```javascript
const api = "http://127.0.0.1:8000";
const model = await fetch(`${api}/model`).then((response) => response.json());
const { domain, types, primaryType, maxLifetimeSeconds } = model.authorization;
const [owner] = await window.ethereum.request({ method: "eth_requestAccounts" });
const chain = await window.ethereum.request({ method: "eth_chainId" });
if (Number(chain) !== domain.chainId) throw new Error("Підключіть локальний Anvil");
const hex = (bytes) => "0x" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
const originalSha256 = hex(new Uint8Array(await crypto.subtle.digest("SHA-256", await file.arrayBuffer())));
const nonce = hex(crypto.getRandomValues(new Uint8Array(32)));
const expiresAt = Math.floor(Date.now() / 1000) + maxLifetimeSeconds;
const minSsim = 9500;
const message = { owner, originalSha256, minSsim, modelId: model.modelId, nonce, expiresAt };
const signature = await window.ethereum.request({
  method: "eth_signTypedData_v4", params: [owner, JSON.stringify({ domain, types, primaryType, message })],
});
const form = new FormData();
form.append("image", file);
for (const [field, value] of Object.entries({ owner, minSsim, nonce, expiresAt, signature })) {
  form.append(field, String(value));
}
const response = await fetch(`${api}/requests`, { method: "POST", body: form });
const result = await response.json();
```

Після `503` зі станом `retryable` перевірте `/requests/{requestId}`. Для відновлення виконайте той самий запит зі свіжим nonce та підписом. `process_request` перевіряє існуючий запис і журнал транзакції до надсилання. Сервер приймає підписи EOA. Транзакції створення, прийняття й завершення угоди має підписувати гаманець відповідного користувача через майбутній інтерфейс.

```bash
api=http://127.0.0.1:8000
curl -sS "$api/health"
curl -sS "$api/requests/$file_id"
curl -sS "$api/files/$file_id/content" -o compressed.bin
curl -sS -F 'file=@compressed.bin' "$api/files/$file_id/integrity"
curl -sS "$api/events?fileId=$file_id&fromBlock=0"
```

Використайте `fileId` із відповіді `POST /requests`. Відхилення за порогом повертає `422`, `status=rejected` і кількість кодувань. Інші помилки містять `error.code` і `error.message`, зокрема `401 invalid_signature`, `409 nonce_used`, `413` для завеликого вводу, `415 unsupported_format` і `404 unknown_file`. Для результату перевірки цілісності `accepted=false` є коректною відповіддю `200`.

## Фактична перевірка

На синтетичному фрагменті з `oracle/fixtures/original.png` справжній HTTP-запит через Uvicorn, HGB, Anvil і Kubo повернув `201`. Вибрано WebP 55 за одну спробу. Прогноз SSIM — 0,954666, вимір — 0,987598. Розмір 1 966 Б замість 2 922 Б, прогноз 752,27 Б. Економія проти вхідного PNG — 956 Б. Два одночасні запити з тим самим підписом повернули `201` і `503 oracle_busy`. Anvil створив один блок реєстрації. Підписаний повтор повернув `200`, недосяжний поріг 1,0 — `422` після 12 кодувань. В обох випадках нових блоків не з’явилося. Отриманий із Kubo файл пройшов звірку, змінені байти відхилено, `QualityAudited` прочитано з Anvil. [Протокол HTTP](results/anvil-api.json)

`jpeg85Comparison` містить результат одного локального кодування того самого оригіналу за параметрами JPEG 85, його фактичний SSIM і проходження порога. У прогоні JPEG 85 дав 4 958 Б і SSIM 0,985213 за порога 0,95. За контрольного тарифу 1 000 000 000 wei/Б оцінка зберігання становила 4 958 000 000 000 wei для JPEG 85 і 1 966 000 000 000 wei для HGB. Економія HGB — 2 992 Б і 2 992 000 000 000 wei. Це оцінка зберігання за однаковим тарифом. Порівняння JPEG не виконує завантаження в Kubo, реєстрацію, угоду чи вимірювання газу. Якщо JPEG 85 не проходить поріг, API повертає його виміряні розмір і SSIM, а поля економії та плати за JPEG відсутні. Старий успішний запит можна доповнити порівнянням зі свіжим підписом без нової реєстрації.

`decision` описує саме цей запит і містить `featureValues` з п’ятьма ознаками, які отримав регресор. Тут 12 із 12 конфігурацій прогнозовано пройшли поріг. WebP 55 був першим за прогнозованим розміром і пройшов фактичне вимірювання з першої спроби. `validationErrorQ95` відображає емпіричні 95-ті процентилі похибок на валідаційній вибірці. Фактичний SSIM отримується після декодування.

```bash
python -m unittest discover -s tests/backend -p test_api.py -v
CHAINCOMPRESS_TEST_LIVE=1 python -m unittest discover -s tests/backend -p test_live_api.py -v
```

Для реального тесту потрібні підготовлений Oracle key у змінній середовища й локальні інструменти з інструкції запуску. Тест запускає власний Uvicorn, Anvil і Kubo. Додайте `CHAINCOMPRESS_API_EVIDENCE=docs/lr3/results/anvil-api.json`, щоб зберегти новий протокол без підписів і секретів.
