import { useEffect, useState } from 'react'
import { number, shorten } from './domain.js'

export function Status({ good, children }) {
  return <span className={`tag ${good === true ? 'tag-good' : good === false ? 'tag-warn' : ''}`}>{children}</span>
}

export function Notice({ children, error = false }) {
  return children ? <div className={`notice${error ? ' notice-error' : ''}`} role={error ? 'alert' : 'status'}>{children}</div> : null
}

export function Copy({ value, label }) {
  const [feedback, setFeedback] = useState('')
  if (!value) return <span>—</span>
  return <button type="button" className="copy" title={value} aria-label={`Скопіювати ${label || 'значення'}`}
    onClick={async () => {
      try { await navigator.clipboard.writeText(value); setFeedback('Скопійовано') }
      catch { setFeedback('Не вдалося скопіювати') }
    }}><code>{shorten(value)}</code><span>{feedback || '⧉'}</span></button>
}

export function useObjectUrl(blob) {
  const [url, setUrl] = useState('')
  useEffect(() => {
    if (!blob) { setUrl(''); return }
    const objectUrl = URL.createObjectURL(blob)
    setUrl(objectUrl)
    return () => URL.revokeObjectURL(objectUrl)
  }, [blob])
  return url
}

export function Table({ columns, children }) {
  return <div className="table-scroll"><table><thead><tr>{columns.map((column) => <th key={column} scope="col">{column}</th>)}</tr></thead>
    <tbody>{children}</tbody></table></div>
}

export function FileSelect({ label, name, onFile }) {
  const [filename, setFilename] = useState('')
  return <label className="file-select">
    {label}
    <span className="file-control">
      <input type="file" name={name} aria-label={label} onChange={(event) => {
        const file = event.target.files[0] || null
        setFilename(file?.name || '')
        onFile?.(file)
      }} />
      <span className="file-button" aria-hidden="true">Вибрати файл</span>
      <span>{filename || 'Файл не вибрано'}</span>
    </span>
  </label>
}

export function TxStatus({ state }) {
  if (!state?.phase) return null
  return <div className="transaction"><Status good={state.error ? false : state.gasUsed != null ? true : undefined}>{state.phase}</Status>
    {state.hash && <Copy value={state.hash} label="хеш транзакції" />}
    {state.gasUsed != null && <small>{number(state.gasUsed)} gas · блок {state.block}</small>}
    <Notice error>{state.error}</Notice></div>
}

export const EVENT_LABELS = {
  FileRegistered: 'Файл зареєстровано', QualityAudited: 'Якість перевірено', ModelRegistered: 'Модель зареєстровано',
  ModelStatusChanged: 'Стан моделі змінено', OracleReplaced: 'Оракула замінено', DealCreated: 'Угоду створено',
  DealAccepted: 'Угоду прийнято', DealSettled: 'Угоду завершено', DealRefunded: 'Кошти повернено',
  Withdrawal: 'Кошти виведено', Paused: 'Контракт призупинено', Unpaused: 'Роботу контракту відновлено',
}

export const eventKey = (event) => `${event.transactionHash}:${event.logIndex}`
