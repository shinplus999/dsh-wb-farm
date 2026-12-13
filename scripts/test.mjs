#!/usr/bin/env node
/**
 * Test plugin không cần dsh thật: mock ctx (tools/webServer/effect), gọi apply(),
 * rồi gọi thẳng handler của /workbuddy và /workbuddy/api.
 *
 *   node scripts/test.mjs
 */
import { Readable } from 'node:stream'

const tools = new Map()
const routes = new Map()
const logs = []

const ctx = {
  logger: { info: (m) => logs.push(String(m)), warn: (m) => logs.push(String(m)) },
  tools: { register: (t) => tools.set(t.name, t) },
  webServer: {
    port: 3080,
    register: ({ path, handler }) => { routes.set(path, handler); return () => {} },
  },
  effect: (fn) => { const d = fn(); return () => (typeof d === 'function' ? d() : undefined) },
}

const mod = await import('../lib/index.js')
console.log('export name =', mod.name, '| inject =', mod.inject.join(','))
mod.apply(ctx, { autoStart: false })

let pass = 0
let fail = 0
const ok = (cond, label, extra = '') => {
  if (cond) { pass++; console.log('  PASS', label, extra) }
  else { fail++; console.log('  FAIL', label, extra) }
}

console.log('\n[tools]')
ok(tools.size >= 6, 'đăng ký >= 6 tool', `(${tools.size}: ${[...tools.keys()].join(', ')})`)
for (const n of ['workbuddy_status', 'workbuddy_renew', 'workbuddy_add_accounts',
  'workbuddy_buy_mail', 'workbuddy_settings', 'workbuddy_proxy', 'workbuddy_panel']) {
  ok(tools.has(n), 'có tool ' + n)
}
const sample = tools.get('workbuddy_status')
ok(!!sample.output?.render, 'tool có output.render')
const rendered = sample.output.render({}, { text: 'x' })
ok(Array.isArray(rendered) && rendered[0].type === 'text', 'render trả block text')

console.log('\n[routes]')
ok(routes.has('/workbuddy'), 'có route GET /workbuddy')
ok(routes.has('/workbuddy/api'), 'có route POST /workbuddy/api')

function fakeRes() {
  const chunks = []
  return {
    statusCode: 0,
    headers: {},
    writeHead(code, h) { this.statusCode = code; this.headers = h || {} },
    end(body) { if (body !== undefined) chunks.push(Buffer.from(body)) },
    get body() { return Buffer.concat(chunks).toString('utf8') },
  }
}

// GET /workbuddy
{
  const res = fakeRes()
  routes.get('/workbuddy')({ method: 'GET', headers: {}, socket: { remoteAddress: '127.0.0.1' } }, res)
  ok(res.statusCode === 200, 'panel trả 200')
  ok(/WorkBuddy/.test(res.body), 'panel có tiêu đề WorkBuddy', `(${res.body.length} bytes)`)
  ok(/\/workbuddy\/api/.test(res.body), 'panel gọi API đúng đường dẫn')
}

// POST /workbuddy/api — status
async function callApi(op, extra = {}) {
  const payload = Buffer.from(JSON.stringify({ op, ...extra }))
  const req = Readable.from([payload])
  req.method = 'POST'
  req.headers = { host: '127.0.0.1:3080' }
  req.socket = { remoteAddress: '127.0.0.1' }
  const res = fakeRes()
  await routes.get('/workbuddy/api')(req, res)
  let json = null
  try { json = JSON.parse(res.body) } catch { /* ignore */ }
  return { status: res.statusCode, json, raw: res.body }
}

{
  const r = await callApi('status')
  ok(r.status === 200, 'api status trả 200')
  ok(r.json?.ok === true, 'hub phản hồi ok', r.json?.error ? '| ' + r.json.error : '')
  if (r.json?.ok) {
    ok(Array.isArray(r.json.accounts), 'có mảng accounts', `(${r.json.accounts.length} acc)`)
    ok(typeof r.json.best === 'number', 'có best credit', String(r.json.best))
    for (const a of r.json.accounts) {
      console.log(`       · ${a.nickname} — ${a.remain ?? '?'} credit [${a.enabled ? 'on' : 'off'}]`)
    }
  }
}

{
  const r = await callApi('khong-ton-tai')
  ok(r.json?.ok === false && /không hỗ trợ/.test(r.json.error || ''), 'op lạ bị từ chối')
}

{
  // không phải localhost -> 403
  const payload = Buffer.from(JSON.stringify({ op: 'status' }))
  const req = Readable.from([payload])
  req.method = 'POST'
  req.headers = {}
  req.socket = { remoteAddress: '10.0.0.5' }
  const res = fakeRes()
  await routes.get('/workbuddy/api')(req, res)
  ok(res.statusCode === 403, 'chặn request ngoài localhost')
}

console.log(`\n${pass} pass, ${fail} fail`)
process.exitCode = fail ? 1 : 0
// để các socket fetch đóng hẳn trước khi thoát (tránh assert libuv trên Windows)
setTimeout(() => process.exit(process.exitCode), 120)
