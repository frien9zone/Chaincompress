import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { JsonRpcProvider, formatEther, getAddress } from 'ethers'
import abis from 'virtual:chaincompress-abi'
import { api, eventPages } from './client.js'
import { assertWallet, contractsAt, guardedSigner, switchAnvil, transact, validateDeployment, walletError } from './chain.js'
import { CHAIN_ID, relevantEvents } from './domain.js'
import { Copy, EVENT_LABELS, Notice, Status, eventKey } from './ui.jsx'
import Compression from './Compression.jsx'
import Deals from './Deals.jsx'
import Audit, { Monitor } from './Audit.jsx'

const NAV = [['compression', '↑', 'Стиснення'], ['deals', '▤', 'Угоди зберігання'], ['audit', '✓', 'Аудит'], ['monitor', '◉', 'Моніторинг']]
const EMPTY_WALLET = { account: '', chainId: null, balance: null }
const injectedWallet = () => window.ethereum?.providers?.find((provider) => provider.isMetaMask) || window.ethereum

function useProject() {
  const [project, setProject] = useState({ model: null, health: null, events: [], stale: false })
  const cursor = useRef({ salt: null, nextBlock: 0 })
  const reading = useRef(false)
  const refresh = useCallback(async () => {
    if (reading.current) return
    reading.current = true
    let health = null
    try {
      const [deployment, check] = await Promise.allSettled([api('/model'), api('/health')])
      health = check.status === 'fulfilled' ? check.value : null
      if (deployment.status !== 'fulfilled') throw deployment.reason
      const model = deployment.value
      validateDeployment(model)
      const salt = model.authorization.domain.salt
      let reset = cursor.current.salt !== salt
      let page = await eventPages(api, reset ? 0 : cursor.current.nextBlock)
      if (!reset && page.nextBlock < cursor.current.nextBlock) { reset = true; page = await eventPages(api) }
      cursor.current = { nextBlock: page.nextBlock, salt }
      setProject((previous) => ({ model, health, stale: check.status !== 'fulfilled', events: reset ? page.events :
        page.events.length ? [...previous.events, ...page.events] : previous.events }))
    } catch {
      setProject((previous) => ({ ...previous, health, stale: true }))
    } finally { reading.current = false }
  }, [])
  useEffect(() => {
    refresh()
    const timer = setInterval(refresh, 4500)
    return () => clearInterval(timer)
  }, [refresh])
  return { ...project, refresh }
}

function useWallet() {
  const [wallet, setWallet] = useState(EMPTY_WALLET)
  const [error, setError] = useState('')
  const [connecting, setConnecting] = useState(false)
  const revision = useRef(0)
  const sync = useCallback(async () => {
    const injected = injectedWallet()
    if (!injected) return
    const current = ++revision.current
    try {
      const [accounts, chain] = await Promise.all([
        injected.request({ method: 'eth_accounts' }), injected.request({ method: 'eth_chainId' }),
      ])
      if (current !== revision.current) return
      const account = accounts[0] ? getAddress(accounts[0]) : ''
      const chainId = BigInt(chain)
      setWallet((previous) => ({ account, chainId, balance: previous.account === account && previous.chainId === chainId ? previous.balance : null }))
      if (account && chainId === CHAIN_ID) {
        const balance = BigInt(await injected.request({ method: 'eth_getBalance', params: [account, 'latest'] }))
        if (current === revision.current) setWallet({ account, chainId, balance })
      }
    } catch {
      if (current === revision.current) setWallet((previous) => ({ ...previous, balance: null }))
    }
  }, [])
  useEffect(() => {
    const injected = injectedWallet()
    sync()
    injected?.on?.('accountsChanged', sync)
    injected?.on?.('chainChanged', sync)
    const disconnect = () => { revision.current++; setWallet(EMPTY_WALLET) }
    injected?.on?.('disconnect', disconnect)
    const timer = setInterval(sync, 5000)
    return () => {
      clearInterval(timer)
      injected?.removeListener?.('accountsChanged', sync)
      injected?.removeListener?.('chainChanged', sync)
      injected?.removeListener?.('disconnect', disconnect)
    }
  }, [sync])

  async function connect(model, switchNetwork) {
    const injected = injectedWallet()
    if (!injected) { setError('Розширення MetaMask недоступне в цьому браузері.'); return }
    setConnecting(true); setError('')
    try {
      if (switchNetwork) await switchAnvil(injected, model)
      else await injected.request({ method: 'eth_requestAccounts' })
      await sync()
    } catch (error) { setError(walletError(error, switchNetwork ? 'перемикання мережі' : 'підключення')) }
    finally { setConnecting(false) }
  }
  return { wallet, walletErrorText: error, connecting, connect, sync }
}

export default function App() {
  const { model, health, events, stale, refresh } = useProject()
  const { wallet, walletErrorText, connecting, connect, sync } = useWallet()
  const [page, setPage] = useState('compression')
  const [open, setOpen] = useState(false)
  const [seen, setSeen] = useState(new Set())
  const [tx, setTx] = useState({})
  const [sending, setSending] = useState(false)
  const inFlight = useRef(false)
  const reader = useMemo(() => {
    if (!model) return null
    const rpc = new JsonRpcProvider(model.rpcUrl, undefined, { batchMaxCount: 1 })
    return { rpc, contracts: contractsAt(model, abis, rpc) }
  }, [model?.rpcUrl, model?.authorization.domain.salt])
  useEffect(() => () => reader?.rpc.destroy(), [reader])
  const userEvents = relevantEvents(events, wallet.account)
  const unread = userEvents.filter((item) => !seen.has(eventKey(item))).length

  async function signedContext() {
    const injected = injectedWallet()
    await assertWallet(injected, wallet.account)
    const fresh = await api('/model')
    if (model && fresh.authorization.domain.salt !== model.authorization.domain.salt) {
      refresh()
      throw new Error('Розгортання Anvil змінилося. Перевірте дані перед підписом.')
    }
    return { ...await guardedSigner(injected, wallet.account, fresh, abis), fresh, injected }
  }

  async function send(operation) {
    if (inFlight.current || tx.uncertain) return
    inFlight.current = true
    setSending(true)
    let connection
    let current = { phase: 'Перевіряємо гаманець і контракти' }
    setTx(current)
    try {
      connection = await signedContext()
      await operation(connection, (method, args) => transact(method, args, () => assertWallet(connection.injected, wallet.account), (state) => {
        current = state
        setTx(state)
      }))
      refresh(); sync()
    } catch (error) {
      const receipt = error.receipt
      setTx({ ...current, phase: current.hash && !receipt ? 'Підтвердження ще не отримано' : 'Транзакцію не виконано',
        hash: receipt?.hash || current.hash, gasUsed: receipt?.gasUsed, block: receipt?.blockNumber,
        error: walletError(error, 'транзакцію'), uncertain: Boolean(current.hash && !receipt) })
    } finally { connection?.browser.destroy(); inFlight.current = false; setSending(false) }
  }

  async function inspectReceipt() {
    if (!reader || !tx.hash) return
    try {
      const receipt = await reader.rpc.getTransactionReceipt(tx.hash)
      if (!receipt) { setTx({ ...tx, error: 'Квитанція ще відсутня в Anvil.' }); return }
      setTx({ phase: receipt.status === 1 ? 'Підтверджено' : 'Транзакцію відхилено', hash: receipt.hash,
        gasUsed: receipt.gasUsed, block: receipt.blockNumber, error: receipt.status === 0 ? 'Транзакція завершилася помилкою.' : '' })
      refresh(); sync()
    } catch { setTx({ ...tx, error: 'Не вдалося прочитати квитанцію з RPC.' }) }
  }

  function toggleNotifications() {
    if (!open) setSeen(new Set(userEvents.map(eventKey)))
    setOpen(!open)
  }

  const viewProps = { events, reader, model, wallet, tx, sending: sending || tx.uncertain, send, inspectReceipt }
  return <>
    <header className="topbar">
      <a className="brand" href="#compression" onClick={() => setPage('compression')}><span className="brand-mark" aria-hidden="true">CC</span><strong>ChainCompress</strong></a>
      <div className="top-actions">
        <Status good={stale ? false : health?.ready}><span className="status-dot" />{stale ? 'API недоступний' : health?.ready ? 'Anvil · 31337' : health ? 'Перевірте сервіси' : 'Підключення…'}</Status>
        <div className="notifications">
          <button type="button" className="button secondary notify" aria-expanded={open} onClick={toggleNotifications}>Сповіщення{unread > 0 && <span className="count">{unread}</span>}</button>
          {open && <section className="notification-pop" aria-label="Сповіщення гаманця"><h2>Сповіщення</h2>
            {userEvents.length ? <ul>{userEvents.slice(-8).reverse().map((entry) => <li key={eventKey(entry)}><div><strong>{EVENT_LABELS[entry.event]}</strong>
              <small>Блок {entry.blockNumber}</small></div><Copy value={entry.transactionHash} label="хеш події" /></li>)}</ul>
              : <p className="fine">{wallet.account ? 'Для цього гаманця подій ще немає.' : 'Підключіть гаманець, щоб бачити свої події.'}</p>}</section>}
        </div>
        {!wallet.account ? <button className="button primary" onClick={() => connect(model, false)} disabled={connecting}>{connecting ? 'Підключаємо…' : 'Підключити MetaMask'}</button>
          : <div className="wallet-state"><Copy value={wallet.account} label="адресу гаманця" />
            {wallet.chainId === CHAIN_ID && wallet.balance !== null && <small>{formatEther(wallet.balance).replace('.', ',')} ETH</small>}</div>}
      </div>
    </header>
    <div className="workspace">
      <aside className="sidebar"><nav aria-label="Розділи ChainCompress">{NAV.map(([id, icon, label]) =>
        <button type="button" key={id} onClick={() => setPage(id)} aria-current={page === id ? 'page' : undefined}><span aria-hidden="true">{icon}</span>{label}</button>
      )}</nav>
      <div className="network-note"><span className="status-dot" /><span>Локальне середовище</span></div></aside>
      <main className="main">
        {walletErrorText && <Notice error>{walletErrorText}</Notice>}
        {wallet.account && wallet.chainId !== CHAIN_ID && <div className="network-warning"><Notice>Потрібна мережа Anvil (31337).</Notice>
          <button className="button secondary" onClick={() => connect(model, true)} disabled={!model || connecting}>Перемкнути мережу</button></div>}
        {stale && <Notice>Зв’язок із FastAPI втрачено. Стан оновиться після відновлення.</Notice>}
        <div hidden={page !== 'compression'}><Compression {...{ wallet, model, health, signedContext, refresh }} /></div>
        {page === 'deals' && <Deals {...viewProps} />}
        {page === 'audit' && <Audit {...viewProps} />}
        {page === 'monitor' && <Monitor {...{ events, health, stale }} />}
      </main>
    </div>
  </>
}
