# IPFS, заглушка оракула і перевірка цілісності ChainCompress

Етап 4 виконано в гілці `lab2-blockchain` на Windows x64. Демонстрація завантажує JPEG в ізольований Kubo, реєструє його в локальному Anvil, повторно читає метадані з контракту та перевіряє справжню і підмінену копії.

## Середовище

- **Kubo 0.36.0.** Прямий запит до `dist.ipfs.tech` перевищив час очікування. Використано Windows x64 ZIP з офіційного релізу IPFS на GitHub. Його SHA-512 збігся з опублікованим у `dist.json` значенням `8d986cd5604aa2e956eb21b4601603ce1dfe5a7c22a5838cea002faac1158d9db30a84a5f466bde79bb696005a5cb85ef1fc88f40e492609ad8496b392a04c15`. Каталог `%LOCALAPPDATA%\Programs\Kubo\0.36.0\bin` додано до користувацького PATH зі збереженням попередніх записів. У Git Bash виконано `ipfs version`. [Реліз Kubo](https://github.com/ipfs/kubo/releases/tag/v0.36.0), [офіційна контрольна сума](https://dist.ipfs.tech/kubo/v0.36.0/dist.json).
- **Python 3.12.14.** Системний псевдонім `python` не запускався, а `py --list` не знайшов інтерпретаторів. Робочий інтерпретатор із комплекту Codex створив `.venv`. Залежності встановлено тільки в це середовище. Прямі залежності — Pillow 11.3.0, NumPy 2.2.6, SciPy 1.15.3, scikit-image 0.25.2 і web3 7.12.0. Зафіксовано також транзитивні версії. [Файл залежностей](../../oracle/requirements.txt).
- **Локальні вузли.** Автоматичний сценарій створює новий каталог `.chaincompress-local/run-*/ipfs` і задає його через `IPFS_PATH`. У Kubo порожні `Bootstrap` і `Addresses.Swarm`. Демон запускається з `--offline`, а API та шлюз слухають `127.0.0.1`. Кожен запуск добирає вільні локальні порти. Anvil 1.3.1 використовує Prague, chain ID 31337 і чотири демонстраційні акаунти. Локальний стан і конфігурація вузлів ігноруються Git. [Фактичний журнал Kubo](evidence/kubo.log).

## Вхідні дані та реєстрація

`oracle/fixtures/` містить програмно створене PNG 192 × 192, JPEG якості 85 з підвибіркою 4:2:0 та змінений JPEG із доданим кольоровим прямокутником. `compression.json` задає `codec = JPEG`, `quality = 85` і `minSsim = 9500`. `stub-model.json` є демонстраційним артефактом, який задає версію і два сталі прогнози. Його сирі байти використовуються для SHA-256 артефакту. `modelId` — SHA-256 ASCII-імені версії `chaincompress-stub-v1`.

1. `deploy_local.py` читає ABI і байткод з артефактів Forge в `out/`. Послідовно розгортає `ModelAudit`, `FileRegistry` та `StorageDeal`, призначає реєстру `REGISTRY_ROLE` і реєструє активну демонстраційну модель. Адреси, chain ID, хеш генезис-блока та публічні адреси ролей записуються в локальний `deployment.json`. Перед транзакціями скрипт перевіряє адресу loopback, клієнт Anvil, chain ID 31337 і наявність відправника серед відкритих локальних акаунтів. Ключі та seed-фрази скриптам не передаються.
2. `oracle_stub.py` читає PNG, JPEG і метадані, перевіряє версію моделі та роль оракула. Розмір і SHA-256 отримує з байтів. SSIM вимірює після декодування на каналі яскравості з `data_range=255`, гаусовим вікном, `sigma=1.5` і `use_sample_covariance=False` за методикою ноутбука. Результат масштабується до 10 000 з округленням униз і порівнюється з порогом. `modelInputHash` обчислюється з п’яти фактичних ознак, коду кодека та якості за канонічним форматом етапу 3. [Ноутбук ЛР № 1](../../notebooks/div2k_analysis.ipynb), [специфікація входу моделі](contracts-implementation.md#канонічний-вхід-моделі), [документація SSIM](https://scikit-image.org/docs/0.26.x/api/skimage.metrics.html#skimage.metrics.structural_similarity).
3. Модуль `ipfs.py` використовує локальний HTTP RPC Kubo з обмеженням часу й розміру відповіді. Це дозволяє передавати і перевіряти байти без проміжних файлів та явно обробляти HTTP-помилки. Модуль викликає `add` з CIDv1 і SHA2-256, читає байти через `cat`, звіряє їх і SHA-256 з оригіналом завантаження та підтверджує рекурсивний pin через `pin/add` і `pin/ls`. [RPC API Kubo](https://docs.ipfs.tech/reference/kubo/rpc/).
4. Оракул формує `FileInput` в порядку з фактичного ABI, викликає `registerFile`, перевіряє статус квитанції та подію `FileRegistered`. Потім читає `getFile` і порівнює всі 14 полів. Сталий `requestId` формується з адреси власника, двох файлових хешів, ID моделі, порога і параметрів кодування. Можна передати явний `--request-id`. Для наявного ID скрипт звіряє попередній запис і відповідні байти. Точний повтор завершується без нової транзакції, конфлікт полів повертає помилку. Якщо RPC не підтвердив транзакцію, скрипт повторно читає реєстр, перш ніж визначити результат.

## Як перевіряється цілісність

`verify_integrity.py` читає `cid`, `compressedHash` і `sizeBytes` через `FileRegistry.getFile`. Для сценарію A він отримує JPEG з IPFS за CID. Для сценарію B параметр `--received-file` передає змінений файл перевіряючому для того самого `fileId`. Обидва сценарії обчислюють SHA-256 отриманих байтів і звіряють розмір. Код `0` означає збіг, `1` — відхилення вмісту, `2` — помилку налаштування, читання або RPC. Підміна відбувається на рівні отриманої копії. Сценарій перевірив, що номер блока і запис `FileRegistry` залишилися тими самими під час повторної реєстрації та обох перевірок.

CID ідентифікує IPFS-блок із версією, кодеком і multihash. `compressedHash` — SHA-256 сирих байтів усього JPEG. У цьому прогоні JPEG умістився в одному блоці `raw`, тому дайджест цього блока збігся з SHA-256 JPEG. Для багатоблокового UnixFS кореневий CID описує структуру блоків. Перевірка файлу завжди працює з байтами, отриманими від `cat`. [CID](https://specs.ipfs.tech/cid/), [CID і хеш файлу](https://docs.ipfs.tech/concepts/content-addressing/#cids-are-not-file-hashes).

## Фактичний прогін

| Параметр | Результат |
| --- | --- |
| Anvil | `anvil/v1.3.1`, chain ID `31337` |
| ModelAudit | `0x5FbDB2315678afecb367f032d93F642f64180aa3` |
| FileRegistry | `0xe7f1725E7734CE288F8367e1Bb143E90bb3F0512` |
| StorageDeal | `0x9fE46736679d2D9a65F0992F2272dE9f3c7fa6e0` |
| `fileId` | `0xca6ce3dbd2bd51de978061bfe8840d17b482ce8a809036b8a1c7a3d9332d62c4` |
| CID | `bafkreidnloentfe5cx56h462jg3vhezt36eqncg5kio7ko7wo56vkme63a` |
| SHA-256 вихідного PNG | `c3dc2351a023db126010e9ed472ecf20f69d926ad4a88eb86a2d92c94e47602d` |
| SHA-256 справжнього JPEG | `6d5b88d9949d15fbe3f3da49b7539333df890688dd521df53bf6777d55309ed8` |
| SHA-256 підміненого JPEG | `5864b680f1a5b57749120c824a29ca9dbe001cfeb48efaac9be02dbc505c4ddd` |
| Вимірювання | 4 958 байтів, SSIM `0,9852129556065742`, у контракті `9852`, поріг `9500` |
| Тестовий прогноз | `predictedSsim = 9700`, `predictedSizeBytes = 5000` |
| `registerFile` | Статус `1`, `0x6dae9fd7b3e855c2f7dcf434922d9efc60968867d31899445698af3a279d4b23` |
| Повторний виклик | `already_registered`, транзакцію не надіслано |
| Справжній JPEG з IPFS | Прийнято, код `0`, SHA-256 та розмір збіглися |
| Підмінений JPEG | Відхилено, код `1`, SHA-256 та розмір відрізняються |
| `auditFile` | Статус `1`, подія `QualityAudited`, `0x6489d514ffd4a613bc63811ca168e7a7010c3541e990eaa3b7443ad07a2ab251` |
| Окремі набори тестів | Forge 24 із 24, Python 9 із 9. `forge build`, `forge fmt --check`, `git diff --check` і `git status --short` виконано. |

У доказах збережено публічні дані локального прогону. [Журнал демонстрації](evidence/demo.log), [адреси й chain ID](evidence/deployment.json), [квитанції семи транзакцій](evidence/receipts.json), [запис FileRegistry](evidence/file-record.json), [обидві перевірки](evidence/integrity-results.json), [матеріал аудиту](evidence/audit-evidence.json).

## Відтворення в Windows Git Bash

У корені репозиторію відкрити новий Git Bash, щоб він отримав актуальний PATH. Якщо VS Code був відкритий до встановлення Kubo і його термінал не бачить `ipfs`, перезапустити VS Code. Для створення середовища придатний Windows CPython 3.12 x64. У цьому прогоні використано інтерпретатор із комплекту Codex.

```bash
ipfs version
anvil --version
forge --version

# Якщо .venv ще немає і Python 3.12 доступний через py.
py -3.12 -m venv .venv

# Варіант створення .venv з наявного комплекту Codex.
"$(cygpath -u "$USERPROFILE")/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe" -m venv .venv
```

Для створення `.venv` виконати одну з двох команд вище. Далі активувати середовище і відтворити прогін. Команда генерації відтворює файли у `oracle/fixtures/` з зафіксованих даних і параметрів.

```bash
source .venv/Scripts/activate
python -m pip install --only-binary=:all: -r oracle/requirements.txt
python -m oracle.images
forge build
python -m unittest discover -s tests/python -v
python -m oracle.local_demo
```

`oracle.local_demo` друкує CID, хеші, квитанції за ідентифікаторами та результати A і B. За замовчуванням нові докази записуються у власний ігнорований каталог прогону. Для матеріалів звіту можна вказати `--evidence-dir docs/lr2/evidence`. Сценарій завершує лише створені ним процеси, зокрема надсилає `ipfs shutdown` вузлу з підтвердженим PeerID.

### Покроковий запуск для скриншотів

У першому терміналі створити окремий репозиторій Kubo. Прив’язки конфігурації задаються перед стартом демона.

```bash
export IPFS_PATH="$(cygpath -aw "$PWD/.chaincompress-local/manual-ipfs")"
if [ ! -f .chaincompress-local/manual-ipfs/config ]; then
  ipfs init --profile=server
fi
MSYS2_ARG_CONV_EXCL='*' ipfs config --json Addresses.API '"/ip4/127.0.0.1/tcp/15001"'
MSYS2_ARG_CONV_EXCL='*' ipfs config --json Addresses.Gateway '"/ip4/127.0.0.1/tcp/18080"'
ipfs config --json Addresses.Swarm '[]'
ipfs config --json Bootstrap '[]'
ipfs daemon --offline
```

У другому терміналі запустити Anvil. `--quiet` прибирає виведення даних демонстраційних акаунтів під час старту.

```bash
anvil --host 127.0.0.1 --port 18545 --chain-id 31337 --hardfork prague --accounts 4 --quiet
```

У третьому терміналі з кореня репозиторію виконати реєстрацію та обидві перевірки.

```bash
source .venv/Scripts/activate
python -m oracle.deploy_local --rpc http://127.0.0.1:18545
python -m oracle.oracle_stub --ipfs-api http://127.0.0.1:15001 > .chaincompress-local/registered.json
cat .chaincompress-local/registered.json
file_id="$(python -c 'import json; print(json.load(open(".chaincompress-local/registered.json"))["record"]["requestId"])')"
python -m oracle.verify_integrity "$file_id" --ipfs-api http://127.0.0.1:15001
python -m oracle.verify_integrity "$file_id" --received-file oracle/fixtures/tampered.jpg --ipfs-api http://127.0.0.1:15001
echo "Код завершення: $?"
```

Після скриншотів натиснути Ctrl+C у терміналах, де запущено власні Kubo й Anvil. Для Kubo також доступна команда `IPFS_PATH="$(cygpath -aw "$PWD/.chaincompress-local/manual-ipfs")" ipfs shutdown`. Якщо запропоновані порти зайняті, автоматичний сценарій підбирає інші.

## Межі реалізації

Тестовий прогноз фіксований у демонстраційному артефакті. Локальний аудит записав реально виміряну оцінку та хеш матеріалу аудиту. Для незалежного аудиту потрібен доступ до оригіналу та повторне вимірювання окремим учасником. Pin демонструє збереження в локальному репозиторії Kubo на час прогону. На етапі 7 `oracle.gas_demo` додав повну угоду з оплатою та окремий сценарій повернення. Доступність усього строку зберігання залишається позаланцюговою умовою. [Квитанції й відтворення](gas-analysis.md).
