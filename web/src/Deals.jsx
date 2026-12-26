import { getAddress } from 'ethers'
import { useEffect, useState } from 'react'
import { CHAIN_ID, DEAL_STATUS, dealActions, dealTerms, number, sameAddress, shorten, timeLabel } from './domain.js'
import { Copy, Notice, Status, Table, TxStatus } from './ui.jsx'

const DEFAULT_RATE = '1000000000'

export default function Deals({ reader, events, wallet, tx, sending, send, inspectReceipt }) {
  const [role, setRole] = useState('owner')
  const [fileId, setFileId] = useState('')
  const [file, setFile] = useState(null)
  const [terms, setTerms] = useState({ provider: '', rate: DEFAULT_RATE, term: '120', window: '900' })
  const [data, setData] = useState({ deals: [], timestamp: 0, credit: 0n, paused: false })
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const { account, chainId } = wallet
  const validWallet = account && chainId === CHAIN_ID
  const owned = events.filter((event) => event.event === 'FileRegistered' && sameAddress(event.args.owner, account))

  useEffect(() => {
    setFile(null)
    if (!reader || !fileId) return
    let active = true
    reader.contracts.FileRegistry.getFile(fileId).then((value) => { if (active) setFile(value) }, () => {
      if (active) setError('Не вдалося прочитати файл у FileRegistry.')
    })
    return () => { active = false }
  }, [reader, fileId])

  useEffect(() => {
    setFileId('')
    setData({ deals: [], timestamp: 0, credit: 0n, paused: false })
  }, [account, reader])

  useEffect(() => {
    if (!reader || !account) return
    let active = true
    let fetching = false
    const storage = reader.contracts.StorageDeal
    const fileOwners = new Map(owned.map((event) => [event.args.fileId, event.args.owner]))
    const ids = [...new Set(events.filter(({ event, args }) => event === 'DealCreated' &&
      (fileOwners.has(args.fileId) || sameAddress(account, args.provider))).map((event) => event.args.dealId))]
    async function read() {
      if (fetching) return
      fetching = true
      try {
        const [deals, block, credit, paused] = await Promise.all([
          Promise.all(ids.map((id) => storage.getDeal(id))), reader.rpc.getBlock('pending'), storage.credits(account), storage.paused(),
        ])
        if (active && block) setData({ deals: deals.reverse(), timestamp: block.timestamp, credit, paused })
      } catch { if (active) setError('Не вдалося оновити угоди з Anvil.') }
      finally { if (active) setLoading(false); fetching = false }
    }
    setLoading(true)
    read()
    const timer = setInterval(read, 5000)
    return () => { active = false; clearInterval(timer) }
  }, [reader, events, account, tx.gasUsed])

  function update(key, value) { setTerms((previous) => ({ ...previous, [key]: value })) }
  let quote
  if (file && sameAddress(file.owner, account)) {
    try { quote = dealTerms(file.sizeBytes, terms.rate, terms.term, terms.window, data.timestamp).value }
    catch { /* The full validation message is shown when submitting. */ }
  }

  async function create(event) {
    event.preventDefault()
    setError('')
    if (!file || !sameAddress(file.owner, account)) { setError('Виберіть файл поточного гаманця.'); return }
    let provider
    try { provider = getAddress(terms.provider.trim()); if (BigInt(provider) === 0n) throw new Error() }
    catch { setError('Введіть коректну ненульову адресу провайдера.'); return }
    await send(async ({ contracts, browser }, execute) => {
      const { FileRegistry, StorageDeal } = contracts
      const [registered, block] = await Promise.all([FileRegistry.getFile(fileId), browser.getBlock('pending')])
      if (!sameAddress(registered.owner, account) || !block) throw new Error('Власника файла або актуальний блок не підтверджено.')
      const { rate, term, acceptBy, value } = dealTerms(registered.sizeBytes, terms.rate, terms.term, terms.window, block.timestamp)
      return execute(StorageDeal.createDeal, [fileId, provider, rate, term, acceptBy, { value }])
    })
  }

  function act(method, ...args) {
    setError('')
    return send(({ contracts }, execute) => execute(contracts.StorageDeal[method], args))
  }

  const deals = data.deals.filter((deal) => sameAddress(account, deal[role]))
  return <>
    <header className="page-heading"><h1>Угоди зберігання</h1><p>Керуйте файлами, строками та виплатами зі свого гаманця.</p></header>
    <div className="segmented" aria-label="Роль">
      <button type="button" aria-pressed={role === 'owner'} onClick={() => setRole('owner')}>Замовник</button>
      <button type="button" aria-pressed={role === 'provider'} onClick={() => setRole('provider')}>Провайдер</button>
    </div>
    {!validWallet && <Notice>Підключіть гаманець до Anvil (31337), щоб керувати угодами.</Notice>}
    {data.paused && <Notice>Створення та прийняття угод призупинено контрактом.</Notice>}
    {role === 'owner' && <section className="panel section">
      <h2>Нова угода</h2>
      <form className="deal-form" onSubmit={create} noValidate>
        <label>Зареєстрований файл<select value={fileId} onChange={(event) => setFileId(event.target.value)} required>
          <option value="">{owned.length ? 'Виберіть файл' : 'Гаманець ще не має зареєстрованих файлів'}</option>
          {[...owned].reverse().map(({ args }) => <option key={args.fileId} value={args.fileId}>{shorten(args.fileId)}</option>)}
        </select></label>
        <label>Адреса провайдера<input value={terms.provider} placeholder="0x…" onChange={(event) => update('provider', event.target.value)} required /></label>
        <label>Тариф, wei/Б<input value={terms.rate} inputMode="numeric" onChange={(event) => update('rate', event.target.value)} required /></label>
        <label>Строк зберігання, с<input value={terms.term} inputMode="numeric" onChange={(event) => update('term', event.target.value)} required /></label>
        <label>Час на прийняття, с<input value={terms.window} inputMode="numeric" onChange={(event) => update('window', event.target.value)} required /></label>
        <div className="quote"><span>Оплата зберігання</span><strong>{quote == null ? '—' : `${number(quote)} wei`}</strong></div>
        <button className="button primary" type="submit" disabled={!validWallet || !file || data.paused || sending}>Створити угоду</button>
      </form>
    </section>}
    <section className="panel section">
      <div className="section-head"><div><h2>{role === 'owner' ? 'Мої угоди' : 'Доступні угоди'}</h2>
        <p className="fine">Кредит гаманця · <strong>{number(data.credit)} wei</strong></p></div>
        <button className="button secondary" type="button" disabled={!validWallet || !data.credit || sending} onClick={() => act('withdraw')}>Вивести кошти</button></div>
      {deals.length ? <Table columns={['Угода', 'Файл', role === 'owner' ? 'Провайдер' : 'Замовник', 'Оплата, wei', 'Строк / стан', 'Дії']}>
        {deals.map((deal) => {
          const actions = dealActions(deal, account, data.timestamp, data.paused)
          return <tr key={String(deal.dealId)}><td>#{deal.dealId.toString()}</td><td><Copy value={deal.fileId} label="ID файла" /></td>
            <td><Copy value={role === 'owner' ? deal.provider : deal.owner} label="адресу" /></td><td>{number(deal.amount)}</td>
            <td><Status good={deal.status === 2n ? true : undefined}>{DEAL_STATUS[Number(deal.status)]}</Status>
              <span className="cell-detail">{deal.status === 0n ? `До ${timeLabel(deal.acceptBy)}` : deal.endsAt ? timeLabel(deal.endsAt) : '—'}</span></td>
            <td><div className="row-actions">
              {role === 'provider' && deal.status === 0n && <button className="button small" disabled={!validWallet || !actions.accept || sending}
                onClick={() => act('acceptDeal', deal.dealId)}>Прийняти</button>}
              {deal.status === 1n && <button className="button small" disabled={!validWallet || !actions.settle || sending}
                onClick={() => act('settleDeal', deal.dealId)}>Завершити</button>}
              {role === 'owner' && deal.status === 0n && <button className="button small" disabled={!validWallet || !actions.refund || sending}
                onClick={() => act('refundExpired', deal.dealId)}>Повернути кошти</button>}
            </div></td></tr>
        })}
      </Table> : <p className="empty">{loading ? 'Завантажуємо угоди…' : 'Для цього гаманця угод ще немає.'}</p>}
    </section>
    <Notice error>{error}</Notice><TxStatus state={tx} />
    {tx.uncertain && <button className="button secondary" onClick={inspectReceipt}>Перевірити квитанцію</button>}
  </>
}
