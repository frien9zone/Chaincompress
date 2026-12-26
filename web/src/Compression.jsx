import { useEffect, useRef, useState } from 'react'
import { API_URL, api, errorText, lookupRequest, makeSignedRequest, submitSigned, validateImage } from './client.js'
import { CHAIN_ID, number, parseSsim, sameAddress, score } from './domain.js'
import { assertWallet, walletError } from './chain.js'
import { Copy, Notice, Status, Table, useObjectUrl } from './ui.jsx'

const PHASE = { processing: 'Оракул обробляє запит…', retryable: 'Запит можна відновити', rejected: 'Поріг якості не досягнуто',
  registered: 'Файл зареєстровано', expired: 'Строк підпису минув' }
const FEATURES = { luma_mean: 'Яскравість', luma_std: 'Розкид яскравості', luma_entropy: 'Ентропія',
  edge_strength: 'Сила контурів', rgb_range_mean: 'Розмах RGB' }

function Comparison({ result }) {
  const baseline = result.jpeg85Comparison
  if (!baseline) return null
  const max = Math.max(result.sizeBytes, baseline.sizeBytes)
  const percent = baseline.meetsThreshold ? 100 * baseline.savedBytesWithHgb / baseline.sizeBytes : null
  return <section className="panel section">
    <h2>Порівняння з JPEG 85</h2>
    <div className="bars" aria-label="Розміри файлів у байтах">
      {[['HGB', result.sizeBytes], ['JPEG 85', baseline.sizeBytes]].map(([label, bytes], index) =>
        <div className="bar-row" key={label}><span>{label}</span><div className="bar-track"><div className={index ? 'bar baseline' : 'bar'}
          style={{ width: `${100 * bytes / max}%` }} /></div><strong>{number(bytes)} Б</strong></div>)}
    </div>
    <Table columns={['Метод', 'Розмір', 'Виміряний SSIM', 'Поріг', 'Зберігання, wei']}>
      <tr><td>HGB · {result.codec} {result.quality}</td><td>{number(result.sizeBytes)} Б</td><td>{score(result.measuredSsim)}</td>
        <td><Status good>Досягнуто</Status></td><td>{number(BigInt(baseline.hgbStorageFeeWei))}</td></tr>
      <tr><td>JPEG 85</td><td>{number(baseline.sizeBytes)} Б</td><td>{score(baseline.measuredSsim)}</td>
        <td><Status good={baseline.meetsThreshold}>{baseline.meetsThreshold ? 'Досягнуто' : 'Не досягнуто'}</Status></td>
        <td>{baseline.meetsThreshold ? number(BigInt(baseline.jpeg85StorageFeeWei)) : '—'}</td></tr>
    </Table>
    {baseline.meetsThreshold ? <p className="fine">Різниця JPEG 85 − HGB · <strong>{number(baseline.savedBytesWithHgb)} Б
      ({number(percent, 2)} %)</strong> і <strong>{number(BigInt(baseline.savedStorageFeeWeiWithHgb))} wei</strong>.
      Розрахунок за однаковим тарифом {number(BigInt(baseline.referenceRateWeiPerByte))} wei/Б.</p>
      : <Notice>JPEG 85 нижче порога SSIM. Порівняння економії для двох придатних результатів недоступне.</Notice>}
  </section>
}

function CompressionResult({ result }) {
  const [blob, setBlob] = useState(null)
  const [previewError, setPreviewError] = useState('')
  const url = useObjectUrl(blob)
  useEffect(() => {
    const controller = new AbortController()
    api(`/files/${result.fileId}/content`, { blob: true, signal: controller.signal }).then(setBlob, (error) => {
      if (!controller.signal.aborted) setPreviewError(error.message)
    })
    return () => controller.abort()
  }, [result.fileId])
  return <>
    <section className="panel section" aria-label="Результат стиснення">
      <div className="section-head"><h2>Результат стиснення</h2><Status good={result.transactionStatus === 1}>Зареєстровано в Anvil</Status></div>
      <div className="result-grid">
        <figure className="preview-result">{url ? <img src={url} alt="Стиснене зображення" />
          : <p>{previewError || 'Завантажуємо з IPFS…'}</p>}
        <a className="button secondary" href={url || `${API_URL}/files/${result.fileId}/content`}
          download={`chaincompress.${result.codec.toLowerCase()}`}>↓ Завантажити файл</a></figure>
        <div>
          <dl className="metrics">
            <div><dt>Кодек · якість</dt><dd>{result.codec} {result.quality}</dd></div>
            <div><dt>Модель</dt><dd>{result.modelVersion}</dd></div>
            <div><dt>SSIM · прогноз / факт</dt><dd>{score(result.predictedSsim)} / {score(result.measuredSsim)}</dd></div>
            <div><dt>Розмір · прогноз / факт</dt><dd>{number(result.predictedSizeBytes, 2)} / {number(result.sizeBytes)} Б</dd></div>
            <div><dt>Мінімальний SSIM</dt><dd>{score(result.minSsim)}</dd></div>
            <div><dt>Кодувань HGB</dt><dd>{result.encodings}</dd></div>
          </dl>
          <Status good={result.measuredSsim >= result.minSsim}>{result.measuredSsim >= result.minSsim ? 'Якість підтверджено після декодування' : 'Нижче порога'}</Status>
          {result.decision && <details className="decision" open><summary>Чому обрано цю конфігурацію</summary>
            <p>Поріг для ранжування — {score(result.decision.effectivePredictionThreshold)}. За прогнозом його пройшли {result.decision.predictedQualifiers}
              {' '}з {result.decision.configurationsPredicted} варіантів. Вибрана конфігурація була № {result.decision.selectedRank} у черзі.
              Спершу оракул перевіряє варіанти, що пройшли прогнозний поріг, за зростанням розміру. Решту — за спаданням SSIM.</p>
            <p>Прогноз для JPEG 85 · SSIM {score(result.decision.jpeg85PredictedSsim)}, {number(result.decision.jpeg85PredictedBytes, 2)} Б.</p>
            {result.decision.featureValues && <dl className="feature-values" aria-label="Вхідні ознаки зображення">
              {Object.entries(FEATURES).map(([field, label]) => <div key={field}><dt>{label}</dt>
                <dd>{number(result.decision.featureValues[field], 3)}</dd></div>)}</dl>}
            <p>На валідаційній вибірці 95-й процентиль абсолютної похибки становить {score(result.validationErrorQ95.ssim)} SSIM
              і {number(result.validationErrorQ95.size_bytes, 2)} Б.</p></details>}
        </div>
      </div>
      <div className="metadata"><span>CID <Copy value={result.cid} label="CID" /></span><span>ID файла <Copy value={result.fileId} label="ID файла" /></span>
        <span>Транзакція <Copy value={result.transactionHash} label="хеш транзакції" /></span></div>
    </section>
    <Comparison result={result} />
  </>
}

export default function Compression({ wallet, model, health, signedContext, refresh }) {
  const [file, setFile] = useState(null)
  const [threshold, setThreshold] = useState('0.95')
  const [signed, setSigned] = useState(null)
  const [result, setResult] = useState(null)
  const [phase, setPhase] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [drag, setDrag] = useState(false)
  const inputRef = useRef(null)
  const inputVersion = useRef(0)
  const url = useObjectUrl(file)
  const pending = signed && !['registered', 'rejected'].includes(result?.status)
  const locked = busy || pending

  async function selectFile(next) {
    if (!next || locked) return
    const version = ++inputVersion.current
    setError(''); setFile(null); setSigned(null); setResult(null)
    try { await validateImage(next); if (version === inputVersion.current) setFile(next) }
    catch (error) { if (version === inputVersion.current) setError(error.message) }
  }

  useEffect(() => {
    if (!signed || result?.status !== 'processing' || busy) return
    let active = true
    const timer = setInterval(async () => {
      try {
        const state = await lookupRequest(api, signed.requestId)
        if (active && state && state.status !== 'processing') { setResult(state); refresh() }
      } catch { /* The same signed request remains available for another check. */ }
    }, 3500)
    return () => { active = false; clearInterval(timer) }
  }, [signed, result?.status, busy, refresh])

  async function compress(event) {
    event.preventDefault()
    if (!file || busy) return
    setBusy(true); setError(''); setPhase('Перевіряємо стан запиту…')
    let connection
    try {
      const current = pending ? signed : null
      let state = null
      if (current) {
        state = await lookupRequest(api, current.requestId)
        if (state && ['registered', 'rejected', 'processing'].includes(state.status)) {
          setResult(state); refresh(); return
        }
        if (!sameAddress(wallet.account, current.fields.owner)) throw new Error('Поверніться до гаманця, який підписав цей запит.')
      }
      connection = await signedContext()
      const { fresh, signer, injected } = connection
      if (!fresh.active || !fresh.artifactMatches) throw new Error('Активна модель HGB недоступна.')
      if (current && fresh.authorization.domain.salt !== current.salt) throw new Error('Локальне розгортання змінилося. Оновіть сторінку для нового запиту.')
      let envelope = current
      if (!envelope || state?.status === 'retryable' || Date.now() >= envelope.fields.expiresAt * 1000) {
        setPhase('Підпишіть запит у MetaMask…')
        envelope = await makeSignedRequest(fresh, signer, file, current ? current.fields.minSsim : parseSsim(threshold))
        if (current && envelope.requestId !== current.requestId) throw new Error('Новий підпис змінив ідентифікатор запиту.')
        setSigned(envelope)
        setResult({ status: 'processing', requestId: envelope.requestId })
      }
      setPhase('Оракул стискає та перевіряє зображення…')
      const response = await submitSigned(api, envelope, () => assertWallet(injected, envelope.fields.owner), setPhase)
      setResult(response)
      refresh()
    } catch (error) { setError(walletError(error, 'підпис')) }
    finally { connection?.browser.destroy(); setBusy(false); setPhase('') }
  }

  const ready = wallet.chainId === CHAIN_ID && Boolean(wallet.account) && model?.active && model?.artifactMatches
  return <>
    <header className="page-heading"><h1>Стиснення</h1><p>Завантажте зображення. Оракул добере кодек, перевірить SSIM і зареєструє файл.</p></header>
    <form className="compression-grid" onSubmit={compress} noValidate>
      <section className="panel upload-panel"><div className="section-head"><h2>Вихідне зображення</h2><span className="fine">192 × 192 пкс · один кадр</span></div>
        <input ref={inputRef} type="file" accept="image/png,image/jpeg,image/webp,image/avif" disabled={locked} hidden
          onChange={(event) => { selectFile(event.target.files[0]); event.target.value = '' }} />
        <button type="button" className={`drop-zone${drag ? ' drag' : ''}`} disabled={locked}
          onDragOver={(event) => { event.preventDefault(); if (!locked) setDrag(true) }} onDragLeave={() => setDrag(false)}
          onDrop={(event) => { event.preventDefault(); setDrag(false); selectFile(event.dataTransfer.files[0]) }}
          onClick={() => inputRef.current?.click()}>
          {url ? <><img src={url} alt="Вихідне зображення" /><strong>{file.name}</strong><span>{number(file.size)} Б · вибрати інший файл</span></>
            : <><span className="upload-symbol" aria-hidden="true">↑</span><strong>Виберіть зображення</strong>
              <span>або перетягніть сюди</span><span className="formats">PNG, JPEG, WebP, AVIF · до 8 МіБ</span></>}
        </button>
      </section>
      <section className="panel settings"><h2>Налаштування</h2>
        <label htmlFor="threshold">Мінімальний SSIM</label>
        <div className="threshold-field"><input id="threshold" value={threshold} onChange={(event) => setThreshold(event.target.value)}
          inputMode="decimal" disabled={locked} required /><span>від 0 до 1</span></div>
        <p className="fine">Файл буде зареєстровано після перевірки порога на декодованому зображенні.</p>
        <div className="model-row"><span>Активна модель</span><Status good={Boolean(model?.active && model?.artifactMatches)}>{model?.version || 'Недоступна'}</Status></div>
        <button className="button primary" disabled={!file || !ready || busy || (!pending && health?.ready !== true)} type="submit">
          {busy ? 'Виконуємо…' : pending ? (result?.status === 'retryable' || result?.status === 'expired' ? 'Підписати повторно' : 'Перевірити або продовжити') : 'Підписати й стиснути'}
        </button>
        {!wallet.account && <p className="fine">Підключіть MetaMask, щоб підписати запит.</p>}
        {wallet.account && wallet.chainId !== CHAIN_ID && <Notice>Для стиснення потрібна мережа Anvil.</Notice>}
      </section>
    </form>
    <Notice error>{error}</Notice><Notice>{phase || (result?.status && result.status !== 'registered' ? PHASE[result.status] : '')}</Notice>
    {result?.error && <Notice error>{errorText(result.error.code) || 'Стиснення не виконано.'}{result.encodings ? ` Кодувань: ${result.encodings}.` : ''}</Notice>}
    {pending && <p className="fine">Запит <Copy value={signed.requestId} label="ID запиту" /></p>}
    {result?.status === 'registered' && <CompressionResult key={result.fileId} result={result} />}
  </>
}
