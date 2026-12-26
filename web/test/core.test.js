import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { Wallet, verifyTypedData } from 'ethers'
import { HttpError, eventPages, makeSignedRequest, requestKey, submitSigned } from '../src/client.js'
import { assertWallet, validateDeployment, walletError, transact } from '../src/chain.js'
import { chainScore, dealActions, dealTerms, parseSsim, relevantEvents } from '../src/domain.js'

const proof = JSON.parse(readFileSync(new URL('../../docs/lr3/results/anvil-api.json', import.meta.url), 'utf8'))
const testAddress = (byte) => `0x${byte.repeat(20)}`
const addressA = testAddress('11')
const addressB = testAddress('22')
const addressC = testAddress('33')

test('SSIM input scales exactly and contract values render as ratios', () => {
  assert.equal(parseSsim('0,95'), 9500)
  assert.equal(parseSsim('0.0099'), 99)
  assert.equal(parseSsim('1.0000'), 10000)
  assert.equal(chainScore(9670), '0,967')
  for (const invalid of ['0.00001', '1.01', '1e-1', '-0.3', '']) assert.throws(() => parseSsim(invalid))
})

test('total storage payable and time arithmetic stay exact above JS safe integers', () => {
  const rate = 1234567890123456789012345n
  const size = 9007199254740994n
  const state = dealTerms(size, String(rate), '120', '900', 1800000000)
  assert.equal(state.value, size * rate)
  assert.equal(state.acceptBy, 1800000900n)
  assert.throws(() => dealTerms(size, String(1n << 128n), '120', '900', 1))
})

test('deal action visibility follows real ownership, timing and pause rules', () => {
  const deal = { owner: addressA, provider: addressB, status: 0n, acceptBy: 10n, endsAt: 20n }
  assert.deepEqual(dealActions(deal, addressB, 10, false), { accept: true, settle: false, refund: false })
  assert.equal(dealActions(deal, addressA, 10, false).refund, false)
  assert.equal(dealActions(deal, addressA, 11, true).refund, true)
  assert.equal(dealActions(deal, addressB, 10, true).accept, false)
  assert.equal(dealActions({ ...deal, status: 1n }, addressC, 20, true).settle, true)
})

test('request ID agrees with the actual oracle record', () => {
  const { owner, originalSha256, modelId, requestId } = proof.result
  assert.equal(requestKey(owner, originalSha256, modelId, 9500), requestId)
})

test('EIP-712 uses the API domain and the exact upload bytes', async () => {
  const signer = Wallet.createRandom()
  const domain = { name: 'ChainCompress', version: '1', chainId: 31337, verifyingContract: addressB, salt: `0x${'12'.repeat(32)}` }
  const types = { CompressionRequest: [['owner', 'address'], ['originalSha256', 'bytes32'], ['minSsim', 'uint16'],
    ['modelId', 'bytes32'], ['nonce', 'bytes32'], ['expiresAt', 'uint64']].map(([name, type]) => ({ name, type })) }
  const model = { modelId: proof.result.modelId, authorization: { domain, types: { ...types, EIP712Domain: [] },
    primaryType: 'CompressionRequest', maxLifetimeSeconds: 300 } }
  const file = new File([new Uint8Array([0x00, 0xff, 0x7f])], 'test.png')
  const signed = await makeSignedRequest(model, signer, file, 9500)
  const { signature, ...rest } = signed.fields
  // The byte hash is computed independently of the frontend helper.
  const { createHash } = await import('node:crypto')
  const hash = `0x${createHash('sha256').update(new Uint8Array(await file.arrayBuffer())).digest('hex')}`
  assert.equal(verifyTypedData(domain, types, { ...rest, originalSha256: hash, modelId: model.modelId }, signature), signer.address)
  assert.notEqual(signed.requestId, requestKey(signer.address, hash, model.modelId, 9501))
})

test('wallet guard blocks wrong chain and changed active account', async () => {
  const provider = (chain, accounts) => ({ request: ({ method }) => method === 'eth_chainId' ? chain : accounts })
  await assert.rejects(assertWallet(provider('0x1', [addressA]), addressA), /31337/)
  await assert.rejects(assertWallet(provider('0x7a69', [addressB]), addressA), /акаунт змінився/)
  await assertWallet(provider('0x7a69', [addressA]), addressA)
})

test('wallet setup rejects public RPC and mismatched registry', () => {
  const model = { rpcUrl: 'http://127.0.0.1:8545', contracts: { ModelAudit: addressA, FileRegistry: addressB, StorageDeal: addressC },
    authorization: { domain: { chainId: 31337, verifyingContract: addressB } } }
  validateDeployment(model)
  assert.throws(() => validateDeployment({ ...model, rpcUrl: 'https://example.org' }))
  assert.throws(() => validateDeployment({ ...model, contracts: { ...model.contracts, FileRegistry: addressA } }))
})

test('wallet refusal becomes a Ukrainian message and a failed preflight never sends', async () => {
  assert.match(walletError({ code: 4001 }, 'підпис'), /відхилив підпис/)
  let sends = 0
  const method = () => { sends++ }
  method.staticCall = () => { throw new Error('test revert') }
  await assert.rejects(transact(method, [], async () => {}, () => {}), /test revert/)
  assert.equal(sends, 0)
})

function authorization() {
  return { requestId: proof.result.requestId, file: new File(['image'], 'photo.png'),
    fields: { owner: addressA, signature: '0x1234', nonce: '0x879a', minSsim: 9500, expiresAt: Math.floor(Date.now() / 1000) + 60 } }
}

test('oracle_busy retries the same signature and parameters after confirming no entry', async () => {
  const signed = authorization()
  const forms = []
  const http = async (path, options) => {
    if (path !== '/requests') throw new HttpError(404)
    forms.push(Object.fromEntries(options.body))
    if (forms.length === 1) throw new HttpError(503, { error: { code: 'oracle_busy' } })
    return { status: 'registered', requestId: signed.requestId }
  }
  assert.equal((await submitSigned(http, signed, async () => {}, () => {}, async () => {})).status, 'registered')
  assert.equal(forms.length, 2)
  assert.deepEqual(forms[0], forms[1])
})

test('lost response checks the original ID and does not resubmit a registered file', async () => {
  const signed = authorization()
  let writes = 0
  const http = async (path) => {
    if (path === '/requests') { writes++; throw new HttpError(0) }
    assert.equal(path, `/requests/${signed.requestId}`)
    return { status: 'registered', requestId: signed.requestId }
  }
  assert.equal((await submitSigned(http, signed, async () => {}, () => {}, async () => {})).status, 'registered')
  assert.equal(writes, 1)
})

test('event polling paginates without chasing new blocks and notifications are user scoped', async () => {
  const rows = [
    { event: 'FileRegistered', args: { owner: addressA, fileId: 'F' } },
    { event: 'DealCreated', args: { dealId: '1', fileId: 'F', provider: addressB } },
    { event: 'DealAccepted', args: { dealId: '1' } },
    { event: 'Withdrawal', args: { account: addressC } },
  ]
  assert.equal(relevantEvents(rows, addressA).length, 3)
  assert.deepEqual(relevantEvents(rows, addressC), [rows[3]])
  const paths = []
  await eventPages(async (path) => {
    paths.push(path)
    return paths.length === 1 ? { events: [], nextBlock: 500, headBlock: 700 } : { events: rows, nextBlock: 701, headBlock: 900 }
  })
  assert.deepEqual(paths, ['/events?fromBlock=0', '/events?fromBlock=500&toBlock=700'])
})
