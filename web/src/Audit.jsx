import { getBytes, sha256 } from 'ethers'
import { useEffect, useState } from 'react'
import { api } from './client.js'
import { chainScore, number, parseSsim, score, shorten } from './domain.js'
import { Copy, EVENT_LABELS, FileSelect, Notice, Status, Table, TxStatus, eventKey } from './ui.jsx'

export default function Audit({ events, reader, model, wallet, tx, sending, send, inspectReceipt }) {
  const [picked, setPicked] = useState('')
  const [limit, setLimit] = useState(12)
  const [detail, setDetail] = useState(null)
  const [integrity, setIntegrity] = useState(null)
  const [error, setError] = useState('')
  const [checking, setChecking] = useState(false)
  const [auditor, setAuditor] = useState(false)
  const [auditScore, setAuditScore] = useState('')
  const [evidence, setEvidence] = useState(null)
  const files = events.filter((item) => item.event === 'FileRegistered').reverse()
  const models = events.filter((item) => item.event === 'ModelRegistered').reverse()
  const selected = files.find((item) => item.args.fileId === picked) || files[0]
  const fileId = selected?.args.fileId
  const auditorEvents = events.filter((item) => item.event === 'QualityAudited' && item.args.fileId === fileId).reverse()
  const registration = detail?.fileId === fileId ? detail : null

  useEffect(() => {
    setIntegrity(null); setEvidence(null); setError(''); setDetail(null)
    if (!selected || !reader) return
    let active = true
    Promise.all([api(`/files/${fileId}`), reader.contracts.ModelAudit.getModel(selected.args.modelId),
      reader.rpc.getTransactionReceipt(selected.transactionHash)]).then(([file, model, receipt]) => {
      if (active) { setDetail({ file, fileId, model, receipt }); setAuditScore(String(file.actualSsim / 10_000)) }
    }, () => { if (active) setError('Не вдалося прочитати файл, модель або квитанцію з Anvil.') })
    return () => { active = false }
  }, [reader, fileId, selected?.transactionHash])

  useEffect(() => {
    setAuditor(false)
    if (!reader || !wallet.account) return
    const registry = reader.contracts.FileRegistry
    let active = true
    registry.AUDITOR_ROLE().then((role) => registry.hasRole(role, wallet.account))
      .then((hasRole) => { if (active) setAuditor(hasRole) }, () => { if (active) setAuditor(false) })
    return () => { active = false }
  }, [reader, wallet.account, events.length])

  async function check(event) {
    event.preventDefault()
    const file = new FormData(event.currentTarget).get('file')
    if (!file?.size || file.size > 8 * 1024 * 1024) { setError('Виберіть непорожній файл до 8 МіБ.'); return }
    setChecking(true); setError(''); setIntegrity(null)
    try { setIntegrity({ fileId, ...await api(`/files/${fileId}/integrity`, { method: 'POST', body: new FormData(event.currentTarget) }) }) }
    catch (error) { setError(error.message) }
    finally { setChecking(false) }
  }

  function recordAudit(event) {
    event.preventDefault()
    setError('')
    if (!evidence?.size || evidence.size > 8 * 1024 * 1024) { setError('Додайте файл доказу розміром до 8 МіБ.'); return }
    send(async ({ contracts }, execute) => {
      const registry = contracts.FileRegistry
      if (!await registry.hasRole(await registry.AUDITOR_ROLE(), wallet.account)) throw new Error('Гаманець не має ролі аудитора.')
      const hash = sha256(getBytes(new Uint8Array(await evidence.arrayBuffer())))
      return execute(registry.auditFile, [fileId, parseSsim(auditScore), hash])
    })
  }

  return <>
    <header className="page-heading"><h1>Аудит</h1><p>Історія реєстрацій, оцінки якості та перевірка цілісності файлів.</p></header>
    <section className="panel section"><h2>Зареєстровані файли</h2>
      {files.length ? <Table columns={['ID файла', 'Власник', 'Модель', 'Блок', 'Квитанція']}>
        {files.slice(0, limit).map((entry) => <tr key={eventKey(entry)} className={entry.args.fileId === fileId ? 'selected-row' : ''}>
          <td><button className="text-button" onClick={() => setPicked(entry.args.fileId)} aria-pressed={entry.args.fileId === fileId}>{shorten(entry.args.fileId)}</button></td>
          <td><Copy value={entry.args.owner} label="адресу власника" /></td><td><Copy value={entry.args.modelId} label="ID моделі" /></td>
          <td>{entry.blockNumber}</td><td><Copy value={entry.transactionHash} label="хеш реєстрації" /></td></tr>)}
      </Table> : <p className="empty">У FileRegistry ще немає зареєстрованих файлів.</p>}
      {files.length > limit && <button className="button secondary" onClick={() => setLimit((value) => value + 12)}>Показати ще</button>}
    </section>
    {fileId && <div className="split-grid">
      <section className="panel section"><h2>Дані файла</h2>
        {registration ? <>
          <dl className="metrics"><div><dt>Поріг SSIM</dt><dd>{chainScore(registration.file.minSsim)}</dd></div>
            <div><dt>Прогноз SSIM</dt><dd>{chainScore(registration.file.predictedSsim)}</dd></div>
            <div><dt>Фактичний SSIM</dt><dd>{chainScore(registration.file.actualSsim)}</dd></div>
            <div><dt>Версія моделі</dt><dd>{model?.modelId === registration.file.modelId ? `${model.version} · ` : ''}
              <Status good={registration.model.active}>{registration.model.active ? 'Активна' : 'Неактивна'}</Status></dd></div></dl>
          <dl className="hash-list"><div><dt>CID</dt><dd><Copy value={registration.file.cid} label="CID" /></dd></div>
            <div><dt>SHA-256 оригіналу</dt><dd><Copy value={registration.file.originalHash} label="хеш оригіналу" /></dd></div>
            <div><dt>SHA-256 стисненого файла</dt><dd><Copy value={registration.file.compressedHash} label="хеш стисненого файла" /></dd></div>
            <div><dt>SHA-256 моделі</dt><dd><Copy value={registration.model.artifactHash} label="хеш моделі" /></dd></div></dl>
          {registration.receipt && <p className="fine">Квитанція Anvil · блок {registration.receipt.blockNumber} · {number(registration.receipt.gasUsed)} gas ·
            {' '}статус {registration.receipt.status} <Copy value={registration.receipt.hash} label="хеш транзакції" /></p>}
        </> : <p className="empty">{error ? 'Дані файла недоступні.' : 'Читаємо метадані з контрактів…'}</p>}
      </section>
      <section className="panel section"><h2>Перевірка цілісності</h2>
        <form className="stack" onSubmit={check} key={fileId} noValidate><FileSelect label="Файл для перевірки" name="file" />
          <button className="button primary" disabled={checking}>{checking ? 'Перевіряємо…' : 'Звірити SHA-256'}</button></form>
        {integrity?.fileId === fileId && <div className="stack"><Notice error={!integrity.accepted}>{integrity.accepted ? 'Файл збігається із записом контракту.'
          : 'Розмір або SHA-256 файла відрізняються від запису контракту.'}</Notice><p className="fine">Фактичний SHA-256 <Copy value={integrity.actualSha256} label="фактичний хеш" /></p></div>}
      </section>
    </div>}
    <section className="panel section"><h2>Аудит якості {fileId && <Copy value={fileId} label="ID файла" />}</h2>
      {auditorEvents.length ? <Table columns={['Аудитор', 'SSIM', 'SHA-256 доказу', 'Блок', 'Транзакція']}>
        {auditorEvents.map((entry) => <tr key={eventKey(entry)}><td><Copy value={entry.args.auditor} label="адресу аудитора" /></td>
          <td>{chainScore(entry.args.score)}</td><td><Copy value={entry.args.evidenceHash} label="хеш доказу" /></td>
          <td>{entry.blockNumber}</td><td><Copy value={entry.transactionHash} label="хеш транзакції" /></td></tr>)}
      </Table> : <p className="empty">{fileId ? 'Для цього файла ще не записано аудиту.' : 'Виберіть зареєстрований файл.'}</p>}
      {auditor && fileId && <form className="audit-form" onSubmit={recordAudit} key={fileId} noValidate>
        <label>Перевірений SSIM<input value={auditScore} inputMode="decimal" onChange={(event) => setAuditScore(event.target.value)} required /></label>
        <FileSelect label="Файл доказу" onFile={setEvidence} />
        <button className="button primary" disabled={sending}>Записати аудит</button></form>}
    </section>
    <section className="panel section"><h2>Версії моделей</h2>
      {models.length ? <Table columns={['Версія / ID', 'SHA-256 артефакту', 'Блок', 'Транзакція']}>
        {models.map((entry) => <tr key={eventKey(entry)}><td>{model?.modelId === entry.args.modelId && `${model.version} `}<Copy value={entry.args.modelId} label="ID моделі" /></td>
          <td><Copy value={entry.args.artifactHash} label="хеш артефакту" /></td><td>{entry.blockNumber}</td>
          <td><Copy value={entry.transactionHash} label="хеш транзакції" /></td></tr>)}
      </Table> : <p className="empty">У ModelAudit ще немає версій.</p>}
    </section>
    <Notice error>{error}</Notice><TxStatus state={tx} />
    {tx.uncertain && <button className="button secondary" onClick={inspectReceipt}>Перевірити квитанцію</button>}
  </>
}

export function Monitor({ events, health, stale }) {
  const [decisions, setDecisions] = useState([])
  const recent = events.filter((item) => item.event === 'FileRegistered').slice(-5).reverse()
  const key = recent.map((item) => item.args.fileId).join(',')
  useEffect(() => {
    let active = true
    if (!key) { setDecisions([]); return }
    Promise.allSettled(key.split(',').map((id) => api(`/requests/${id}`))).then((rows) => {
      if (active) setDecisions(rows.flatMap((entry) => entry.status === 'fulfilled' && entry.value.status === 'registered' ? [entry.value] : []))
    })
    return () => { active = false }
  }, [key])
  return <>
    <header className="page-heading"><h1>Моніторинг</h1><p>Стан локальних сервісів і підтверджені події контрактів.</p></header>
    <div className="monitor-health">{[['oracle', 'Оракул'], ['blockchain', 'RPC · Anvil'], ['ipfs', 'IPFS · Kubo']].map(([field, label]) =>
      <section className="panel section" key={field}><h2>{label}</h2><Status good={health?.[field]}>
        {health ? health[field] ? 'Працює' : 'Недоступний' : stale ? 'Зв’язок втрачено' : 'Перевірка…'}</Status></section>)}</div>
    <section className="panel section"><h2>Останні рішення моделі</h2>
      {decisions.length ? <Table columns={['Файл', 'Модель', 'Конфігурація', 'Прогноз / факт SSIM', 'Розмір']}>
        {decisions.map((row) => <tr key={row.fileId}><td><Copy value={row.fileId} label="ID файла" /></td><td>{row.modelVersion}</td>
          <td>{row.codec} {row.quality}</td><td>{score(row.predictedSsim)} / {score(row.measuredSsim)}</td><td>{number(row.sizeBytes)} Б</td></tr>)}
      </Table> : <p className="empty">У журналі API ще немає підтверджених рішень.</p>}
    </section>
    <section className="panel section"><h2>Потік подій</h2>
      {events.length ? <Table columns={['Подія', 'Контракт', 'Блок', 'Транзакція']}>
        {events.slice(-20).reverse().map((entry) => <tr key={eventKey(entry)}><td>{EVENT_LABELS[entry.event] || entry.event}</td>
          <td>{entry.contract}</td><td>{entry.blockNumber}</td><td><Copy value={entry.transactionHash} label="хеш транзакції" /></td></tr>)}
      </Table> : <p className="empty">Підтверджених подій ще немає.</p>}
    </section>
  </>
}
