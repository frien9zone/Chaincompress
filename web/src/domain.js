export const CHAIN_ID = 31337n
export const DEAL_STATUS = ['Створено', 'Активна', 'Завершено', 'Повернено']
export const CODECS = ['JPEG', 'WebP', 'AVIF']
export const sameAddress = (a, b) => Boolean(a && b && a.toLowerCase() === b.toLowerCase())
export const number = (value, digits = 0) => new Intl.NumberFormat('uk-UA', { maximumFractionDigits: digits }).format(value)
export const score = (value) => value == null ? '—' : number(value, 6)
export const chainScore = (value) => value == null ? '—' : score(Number(value) / 10_000)
export const shorten = (value) => value ? `${value.slice(0, 8)}…${value.slice(-4)}` : '—'
export const timeLabel = (seconds) => Number(seconds) ? new Date(Number(seconds) * 1000).toLocaleString('uk-UA') : '—'

export function parseSsim(value) {
  const text = value.trim().replace(',', '.')
  if (!/^(?:0(?:\.\d{1,4})?|1(?:\.0{1,4})?)$/.test(text)) {
    throw new Error('Введіть SSIM від 0 до 1 із точністю до чотирьох знаків.')
  }
  const [whole, fraction = ''] = text.split('.')
  return Number(whole) * 10_000 + Number(fraction.padEnd(4, '0'))
}

function positiveInteger(value, bits, label) {
  if (!/^\d+$/.test(value) || BigInt(value) === 0n || BigInt(value) >= 1n << BigInt(bits)) {
    throw new Error(`${label}: введіть додатне ціле число в допустимому діапазоні.`)
  }
  return BigInt(value)
}

export function dealTerms(size, rateText, termText, windowText, blockTime) {
  const rate = positiveInteger(rateText, 128, 'Тариф')
  const term = positiveInteger(termText, 64, 'Строк')
  const acceptBy = BigInt(blockTime) + positiveInteger(windowText, 64, 'Час на прийняття')
  if (acceptBy + term >= 1n << 64n) throw new Error('Строк угоди перевищує допустиму межу.')
  return { rate, term, acceptBy, value: BigInt(size) * rate }
}

export function dealActions(deal, account, time, paused) {
  const current = BigInt(time)
  return {
    accept: !paused && deal.status === 0n && sameAddress(account, deal.provider) && current <= deal.acceptBy,
    settle: Boolean(account) && deal.status === 1n && current >= deal.endsAt,
    refund: sameAddress(account, deal.owner) && deal.status === 0n && current > deal.acceptBy,
  }
}

export function relevantEvents(events, account) {
  const fileOwners = new Map()
  const participants = new Map()
  return events.filter(({ event, args }) => {
    if (event === 'FileRegistered') fileOwners.set(args.fileId, args.owner)
    if (event === 'DealCreated') participants.set(args.dealId, [fileOwners.get(args.fileId), args.provider])
    return [args.owner, args.provider, args.account, args.auditor, args.previousOracle, args.newOracle,
      fileOwners.get(args.fileId), ...(participants.get(args.dealId) || [])].some((address) => sameAddress(account, address))
  })
}
