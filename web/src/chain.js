import { BrowserProvider, Contract, JsonRpcProvider, getAddress } from 'ethers'
import { CHAIN_ID, sameAddress } from './domain.js'

const NAMES = ['ModelAudit', 'FileRegistry', 'StorageDeal']
const LOCAL_CHAIN = '0x7a69'
const WALLET_ERRORS = {
  NotFileOwner: 'Файл належить іншому гаманцю.', ForbiddenProvider: 'Угода призначена іншому провайдеру.',
  DeadlinePassed: 'Строк прийняття угоди минув.', TooEarly: 'Строк операції ще не настав.',
  NoCredit: 'Гаманець не має доступного кредиту.', InvalidTerms: 'Контракт відхилив умови угоди.',
  InvalidState: 'Стан угоди змінився. Оновіть дані.', IncorrectPayment: 'Сума оплати не збігається з умовами.',
  EnforcedPause: 'Операцію призупинено в контракті.', AccessControlUnauthorizedAccount: 'Гаманець не має потрібної ролі.',
}

export function walletError(error, stage = 'операцію') {
  if ([4001, 'ACTION_REJECTED'].includes(error?.code) || error?.info?.error?.code === 4001 || error?.cancelled) {
    return `Користувач відхилив ${stage} в гаманці.`
  }
  if (error?.code === 'INSUFFICIENT_FUNDS') return 'Недостатньо тестових ETH для оплати й комісії.'
  if (error?.code === 'NETWORK_ERROR') return 'Мережа гаманця змінилася. Перевірте Anvil.'
  if (error?.code === 'CALL_EXCEPTION') return WALLET_ERRORS[error.revert?.name] || 'Контракт відхилив операцію. Перевірте стан і права гаманця.'
  if (error?.code === 'UNKNOWN_ERROR' || error?.code === 'SERVER_ERROR' || error?.code === 'TIMEOUT') return 'Не вдалося отримати відповідь від гаманця або RPC.'
  return error?.message?.match(/[А-Яа-яІіЇїЄє]/) ? error.message : 'Операцію не виконано. Перевірте підключення і стан контрактів.'
}

export function validateDeployment(model) {
  try {
    const url = new URL(model.rpcUrl)
    if (url.protocol !== 'http:' || url.hostname !== '127.0.0.1' || !url.port || url.username || url.password ||
        url.pathname !== '/' || url.search || url.hash || BigInt(model.authorization.domain.chainId) !== CHAIN_ID) throw new Error()
    const addresses = NAMES.map((name) => getAddress(model.contracts[name]))
    if (new Set(addresses).size !== NAMES.length || addresses.some((address) => BigInt(address) === 0n) ||
        !sameAddress(addresses[1], model.authorization.domain.verifyingContract)) throw new Error()
  } catch { throw new Error('API не підтвердив коректне локальне розгортання Anvil.') }
}

export async function assertWallet(injected, account) {
  if (!injected || !account) throw new Error('Спочатку підключіть MetaMask.')
  const [chain, accounts] = await Promise.all([
    injected.request({ method: 'eth_chainId' }), injected.request({ method: 'eth_accounts' }),
  ])
  if (BigInt(chain) !== CHAIN_ID) throw new Error('Перемкніть гаманець на Anvil (31337).')
  if (!sameAddress(accounts[0], account)) throw new Error('Активний акаунт змінився. Повторно перевірте запит.')
}

export async function switchAnvil(injected, model) {
  validateDeployment(model)
  const rpc = new JsonRpcProvider(model.rpcUrl, undefined, { batchMaxCount: 1 })
  try {
    if ((await rpc.getNetwork()).chainId !== CHAIN_ID) throw new Error('RPC не відповідає мережі Anvil (31337).')
    try { await injected.request({ method: 'wallet_switchEthereumChain', params: [{ chainId: LOCAL_CHAIN }] }) }
    catch (error) {
      if (error.code !== 4902 && error.data?.originalError?.code !== 4902) throw error
      await injected.request({ method: 'wallet_addEthereumChain', params: [{ chainId: LOCAL_CHAIN, chainName: 'Anvil — ChainCompress',
        rpcUrls: [model.rpcUrl], nativeCurrency: { name: 'Ether', symbol: 'ETH', decimals: 18 } }] })
      await injected.request({ method: 'wallet_switchEthereumChain', params: [{ chainId: LOCAL_CHAIN }] })
    }
  } finally { rpc.destroy() }
}

export function contractsAt(model, abis, runner) {
  return Object.fromEntries(NAMES.map((name) => [name, new Contract(model.contracts[name], abis[name], runner)]))
}

export async function guardedSigner(injected, account, model, abis) {
  validateDeployment(model)
  await assertWallet(injected, account)
  const browser = new BrowserProvider(injected, 'any')
  const trusted = new JsonRpcProvider(model.rpcUrl, undefined, { batchMaxCount: 1 })
  try {
    const [walletBlock, localBlock, network] = await Promise.all([
      browser.getBlock(0), trusted.getBlock(0), trusted.getNetwork(),
    ])
    if (!walletBlock || walletBlock.hash !== localBlock?.hash || network.chainId !== CHAIN_ID) {
      throw new Error('Гаманець підключено до іншого екземпляра Anvil. Звірте RPC у налаштуваннях MetaMask.')
    }
    await Promise.all(NAMES.map(async (name) => {
      const addr = model.contracts[name]
      const [inWallet, onLocal] = await Promise.all([browser.getCode(addr), trusted.getCode(addr)])
      if (onLocal === '0x' || inWallet !== onLocal) throw new Error('Контракти в гаманці відрізняються від розгортання API.')
    }))
    const signer = await browser.getSigner(account)
    const contracts = contractsAt(model, abis, signer)
    const { FileRegistry, StorageDeal } = contracts
    const [audit, registry] = await Promise.all([FileRegistry.modelAudit(), StorageDeal.fileRegistry()])
    if (!sameAddress(audit, model.contracts.ModelAudit) || !sameAddress(registry, model.contracts.FileRegistry)) {
      throw new Error('Зв’язки між контрактами не відповідають API.')
    }
    await assertWallet(injected, account)
    return { browser, signer, contracts }
  } catch (error) {
    browser.destroy()
    throw error
  } finally { trusted.destroy() }
}

export async function transact(method, args, identityCheck, setState) {
  setState({ phase: 'Підтвердьте транзакцію в MetaMask' })
  await identityCheck()
  await method.staticCall(...args)
  await identityCheck()
  const tx = await method(...args)
  setState({ phase: 'Очікуємо підтвердження', hash: tx.hash })
  let receipt
  try { receipt = await tx.wait(1, 45_000) }
  catch (error) {
    if (error.code !== 'TRANSACTION_REPLACED' || error.cancelled) throw error
    receipt = error.receipt
  }
  if (!receipt || receipt.status !== 1) throw new Error('Транзакцію не підтверджено.')
  setState({ phase: 'Підтверджено', hash: receipt.hash, gasUsed: receipt.gasUsed, block: receipt.blockNumber })
  return receipt
}
