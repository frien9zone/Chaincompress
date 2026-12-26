import { getAddress, getBytes, hexlify, sha256, solidityPacked, toUtf8Bytes } from 'ethers'

export const API_URL = (import.meta.env?.VITE_API_URL || 'http://127.0.0.1:8000').replace(/\/$/, '')
const ERRORS = {
  oracle_busy: 'Оракул зайнятий. Можна безпечно продовжити той самий запит.',
  oracle_unavailable: 'Оракул тимчасово недоступний. Для відновлення цього запиту потрібен новий підпис.',
  authorization_expired: 'Строк підпису минув. Підпишіть той самий запит ще раз.',
  invalid_signature: 'Підпис не відповідає гаманцю або параметрам запиту.',
  nonce_used: 'Цей одноразовий ідентифікатор уже використано.',
  threshold_unreachable: 'Жоден варіант стиснення не досяг заданого SSIM.',
  unsupported_size: 'Завантажте зображення розміром 192 × 192 пікселі.',
  unsupported_format: 'Доступні PNG, JPEG, WebP та AVIF.',
  invalid_image: 'Не вдалося прочитати зображення.',
  multiple_frames: 'Потрібне однокадрове зображення.',
  file_too_large: 'Файл перевищує 8 МіБ.',
  body_too_large: 'Файл перевищує допустимий обсяг.',
  unknown_file: 'Файл відсутній у реєстрі.',
  unknown_request: 'Запит ще відсутній у журналі.',
  ipfs_integrity: 'Дані з IPFS не збігаються із записом контракту.',
  dependency_unavailable: 'Локальна залежність API недоступна.',
}

export class HttpError extends Error {
  constructor(status, body) {
    super(ERRORS[body?.error?.code] || `API повернув помилку HTTP ${status}.`)
    this.status = status
    this.code = body?.error?.code
    this.body = body
  }
}

export function apiClient(base = API_URL, fetcher = globalThis.fetch) {
  return async (path, { blob = false, ...options } = {}) => {
    let response
    try {
      response = await fetcher(`${base}${path}`, { signal: AbortSignal.timeout(35_000), ...options })
    } catch (error) {
      throw new HttpError(0, { error: { code: 'dependency_unavailable' } })
    }
    if (response.ok && blob) return response.blob()
    let body
    try { body = await response.json() } catch { throw new HttpError(response.status) }
    if (!response.ok && !body.status && !(path === '/health' && response.status === 503)) {
      throw new HttpError(response.status, body)
    }
    return body
  }
}

export const api = apiClient()

export function requestKey(owner, originalHash, modelId, minSsim) {
  return sha256(solidityPacked(['bytes', 'address', 'bytes32', 'bytes32', 'uint16', 'bytes'], [
    toUtf8Bytes('ChainCompress/lr3-request/v1\0'), owner, originalHash, modelId, minSsim, toUtf8Bytes('hgb'),
  ]))
}

export async function makeSignedRequest(model, signer, file, minSsim) {
  const { domain, types, primaryType, maxLifetimeSeconds } = model.authorization
  if (primaryType !== 'CompressionRequest') throw new Error('API повернув невідомий формат підпису.')
  const { EIP712Domain: _, ...messageTypes } = types
  const owner = getAddress(await signer.getAddress())
  const originalSha256 = sha256(new Uint8Array(await file.arrayBuffer()))
  const expiresAt = Math.floor(Date.now() / 1000) + maxLifetimeSeconds
  const nonce = hexlify(crypto.getRandomValues(new Uint8Array(32)))
  const message = { owner, originalSha256, minSsim, modelId: model.modelId, nonce, expiresAt }
  const signature = await signer.signTypedData(domain, messageTypes, message)
  return { file, requestId: requestKey(owner, originalSha256, model.modelId, minSsim), salt: domain.salt,
    fields: { owner, minSsim, nonce, expiresAt, signature } }
}

export async function lookupRequest(http, id) {
  try { return await http(`/requests/${id}`) } catch (error) {
    if (error.status === 404) return null
    throw error
  }
}

export async function submitSigned(http, signed, checkWallet, notify = () => {}, pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms))) {
  for (let attempt = 0; attempt < 2; attempt++) {
    await checkWallet()
    if (Date.now() >= signed.fields.expiresAt * 1000) {
      return (await lookupRequest(http, signed.requestId)) || { status: 'expired', requestId: signed.requestId }
    }
    const form = new FormData()
    form.append('image', signed.file)
    for (const [key, value] of Object.entries(signed.fields)) form.append(key, String(value))
    try {
      const state = await http('/requests', { method: 'POST', body: form })
      if (state.status !== 'processing') return state
    } catch (error) {
      if (error.code === 'authorization_expired') return { status: 'expired', requestId: signed.requestId }
      if (error.code !== 'oracle_busy' && error.status !== 0 && error.status !== 503) throw error
      notify(error.message)
    }
    for (let poll = 0; poll < 4; poll++) {
      await pause(900)
      try {
        const state = await lookupRequest(http, signed.requestId)
        if (state && state.status !== 'processing') return state
        // A claimed request remains owned by the server, so poll it instead of posting again.
        if (state && poll === 3) return state
      } catch (error) {
        if (error.status !== 0 && error.status !== 503) throw error
      }
    }
  }
  return { status: 'processing', requestId: signed.requestId }
}

export async function eventPages(http, fromBlock = 0) {
  const events = []
  let nextBlock = fromBlock
  const first = await http(`/events?fromBlock=${fromBlock}`)
  events.push(...first.events)
  nextBlock = first.nextBlock
  while (nextBlock <= first.headBlock) {
    const last = Math.min(nextBlock + 499, first.headBlock)
    const page = await http(`/events?fromBlock=${nextBlock}&toBlock=${last}`)
    if (page.nextBlock <= nextBlock) break
    events.push(...page.events)
    nextBlock = page.nextBlock
  }
  return { events, nextBlock }
}

export async function validateImage(file) {
  if (!file?.size || file.size > 8 * 1024 * 1024) throw new Error('Виберіть файл розміром до 8 МіБ.')
  const head = getBytes(new Uint8Array(await file.slice(0, 16).arrayBuffer()))
  const bytes = hexlify(head)
  const ascii = new TextDecoder().decode(head)
  const matches = bytes.startsWith('0x89504e470d0a1a0a') || bytes.startsWith('0xffd8ff') ||
    (ascii.startsWith('RIFF') && ascii.slice(8, 12) === 'WEBP') ||
    (ascii.slice(4, 8) === 'ftyp' && ['avif', 'avis', 'mif1'].includes(ascii.slice(8, 12)))
  if (!matches) throw new Error('Доступні зображення PNG, JPEG, WebP та AVIF.')
  let image
  try { image = await createImageBitmap(file) } catch { throw new Error('Браузер не зміг відкрити зображення.') }
  try {
    if (image.width !== 192 || image.height !== 192) throw new Error('Зображення має бути 192 × 192 пікселі.')
  } finally { image.close() }
}

export const errorText = (code) => ERRORS[code]
