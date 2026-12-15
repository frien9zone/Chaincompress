# Подготовка Sepolia для ChainCompress

Этот порядок использовался для развёртывания и демонстрации. Публичный прогон ЛР № 2 завершён. Для повторной проверки готовых результатов используйте команды чтения и [опубликованные адреса и квитанции](sepolia-deployment.md). Новый публичный прогон требует отдельного согласования.

## Кошельки и тестовый ETH

Для демонстрации используйте пять свежих адресов Sepolia. Администратор развёртывает контракты, выдаёт роль реестру и регистрирует модель. Оракул регистрирует файл. Аудитор фиксирует результат проверки. Владелец резервирует плату и подтверждает завершение. Провайдер принимает сделку и выводит кредит.

Контракты допускают совмещение ролей. Два адреса позволяют показать, что один участник резервирует средства, а другой получает выплату. Три адреса позволяют дополнительно отделить привилегированные операции. Пять адресов показывают все роли изолированно.

В Windows Git Bash создайте зашифрованные Foundry keystore вне репозитория. `cast wallet new` с указанием каталога запрашивает пароль интерактивно. Команду с `--quiet` запускайте в своём терминале. Проверьте адрес каждого файла командой `cast wallet address`. Локальные аккаунты Anvil для Sepolia не подходят.

```bash
keystore_dir="$HOME/.foundry/keystores"
mkdir -p "$keystore_dir"
for role in admin oracle auditor owner provider; do
  keyfile="$keystore_dir/chaincompress-$role"
  if [ ! -e "$keyfile" ]; then
    cast wallet new --quiet "$keystore_dir" "chaincompress-$role" || break
  fi
  printf '%s\n' "$role"
  cast wallet address --keystore "$keyfile" || break
done
```

Создайте локальный `.chaincompress-local/sepolia-roles.json` и замените пять значений на публичные адреса из предыдущей команды. Для совпадающих адресов скрипт выбирает первый keystore в порядке ролей из примера.

```json
{
  "admin": "PUBLIC_ADMIN_ADDRESS",
  "oracle": "PUBLIC_ORACLE_ADDRESS",
  "auditor": "PUBLIC_AUDITOR_ADDRESS",
  "owner": "PUBLIC_OWNER_ADDRESS",
  "provider": "PUBLIC_PROVIDER_ADDRESS"
}
```

Тестовые монеты бесплатны. Используйте Sepolia faucet из перечня Ethereum.org и передавайте ему только публичный адрес. У бесплатных кранов бывают лимиты и правила допуска. Для этой лабораторной достаточно бесплатных Sepolia ETH, покупка настоящих ETH не требуется. [Краны и сети Ethereum](https://ethereum.org/developers/docs/networks/#sepolia) · [Фактические расходы](sepolia-deployment.md#квитанції-й-витрати)

## RPC и Etherscan

Укажите HTTPS RPC для **Ethereum Sepolia, chain ID 11155111**. Для первичной проверки подходит проверенный публичный адрес `https://ethereum-sepolia-rpc.publicnode.com`. Для продолжительной работы можно использовать свой бесплатный RPC Sepolia. Для 9.2 также создайте ключ в аккаунте Etherscan. Etherscan API V2 выбирает Sepolia по `chainid=11155111`. [PublicNode](https://ethereum.publicnode.com/), [Etherscan API](https://docs.etherscan.io/introduction).

Храните значения в текущем терминале. Скрытый ввод сохраняет их вне истории команд. Пароль keystore вводится только в интерактивном запросе подписания. Для согласования понадобятся публичные адреса и результат `preflight`. В нём отсутствуют RPC URL и API-ключ.

```bash
read -rs -p 'Sepolia HTTPS RPC: ' CHAINCOMPRESS_SEPOLIA_RPC_URL
printf '\n'
export CHAINCOMPRESS_SEPOLIA_RPC_URL
read -rs -p 'Etherscan API key: ' ETHERSCAN_API_KEY
printf '\n'
export ETHERSCAN_API_KEY
```

## Проверка без транзакций

Команда читает chain ID, genesis, текущий блок и балансы. Она пробует оценить конструктор `ModelAudit` от реального администратора и дополняет оценку свежим замером Anvil для операций, зависящих от ещё отсутствующих контрактов. `ready: true` означает, что текущий базовый тариф и проектируемые расходы укладываются в лимиты. Каждая транзакция снова оценивается на Sepolia в момент выполнения.

```bash
source .venv/Scripts/activate
forge build
python -m oracle.demo_scenario preflight --network sepolia \
  --roles .chaincompress-local/sepolia-roles.json \
  --reference docs/lr2/evidence/sepolia/anvil-verified/transactions.json \
  --max-fee-wei 500000000 --spend-cap-wei 30000000000000000
```

## Порядок после отдельного согласования

1. **9.2.** Выполнить Deploy с `--network sepolia --broadcast`, файлом ролей и `--state-dir .chaincompress-local/sepolia`. Он отправляет три транзакции создания и одну транзакцию выдачи `REGISTRY_ROLE`. Остальные роли задаются конструкторами. После каждого шага журнал хранит nonce и квитанцию. Скрипт проверяет байткод, адреса зависимостей и роли.
2. **9.2.** Получить из того же каталога `verify-plan` без флага `--broadcast`. Команда показывает три набора аргументов `forge verify-contract`. Введите Etherscan API key через окружение и проверьте конечный статус для каждого адреса в обозревателе. При подготовке журнала копируйте только безопасный результат и ссылки.
3. **9.3.** После отдельного согласования выполнить `seed` и `demo` с теми же аргументами сети, ролей и каталога. Для Kubo используйте свой изолированный узел, зафиксируйте JPEG и передайте его локальный адрес через `--ipfs-api`. Основной сценарий использует фактическое время Sepolia. [Запуск локального Kubo](ipfs-oracle-implementation.md#покроковий-запуск-для-скриншотів).

Команды ниже предназначены для согласованных частей 9.2 и 9.3. Храните один каталог состояния от развёртывания до аудита.

```bash
sepolia_run=(--network sepolia --roles .chaincompress-local/sepolia-roles.json
             --state-dir .chaincompress-local/sepolia
             --max-fee-wei 500000000 --spend-cap-wei 30000000000000000)

# 9.2
python -m oracle.demo_scenario deploy "${sepolia_run[@]}" --broadcast
python -m oracle.demo_scenario verify-plan "${sepolia_run[@]}"

# 9.3
python -m oracle.demo_scenario seed "${sepolia_run[@]}" --broadcast
python -m oracle.demo_scenario demo "${sepolia_run[@]}" --broadcast \
  --ipfs-api http://127.0.0.1:15001 \
  --rate-wei-per-byte 1000000000 --term 120 --accept-window 900 --wait 240
```

В случае прерывания повторите ту же команду с тем же каталогом и параметрами. Скрипт ищет прежнюю транзакцию по хешу и nonce. При неизвестной замене nonce, отказе транзакции или истёкшем `acceptBy` сначала установите её фактическое состояние. Просроченный резерв возвращается отдельной операцией `refundExpired` после её согласования. После аварийного закрытия программы сохраните `state.json` и проверьте PID из `active.lock` перед снятием оставшейся блокировки. Для новой публичной операции дождитесь двух подтверждений и сверьте квитанцию.
