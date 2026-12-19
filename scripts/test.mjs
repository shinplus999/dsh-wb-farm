#!/usr/bin/env node
/**
 * Test plugin không cần dsh thật: mock ctx (tools/webServer/effect), gọi apply(),
 * rồi gọi thẳng handler của /workbuddy/api.
 *
 * Trang panel HTML riêng (/workbuddy) và tool workbuddy_panel đã bị xoá — UI giờ
 * chỉ nằm trong Settings của dsh (lib/client.js), nên không còn assert cho chúng.
 *
 *   node scripts/test.mjs
 */
import { Readable } from 'node:stream'
import { mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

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
  'workbuddy_buy_mail', 'workbuddy_settings', 'workbuddy_proxy']) {
  ok(tools.has(n), 'có tool ' + n)
}
const sample = tools.get('workbuddy_status')
ok(!!sample.output?.render, 'tool có output.render')
const rendered = sample.output.render({}, { text: 'x' })
ok(Array.isArray(rendered) && rendered[0].type === 'text', 'render trả block text')

console.log('\n[routes]')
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
    ok(typeof r.json.total === 'number' && typeof r.json.best === 'number', 'có tổng credit', String(r.json.total))
    {
      const { totalCredit } = await import('../lib/engine.js')
      const t = totalCredit([
        { enabled: true, banned: false, remain: 120 },
        { enabled: true, banned: true, remain: 500 },
        { enabled: false, banned: false, remain: 300 },
        { enabled: true, banned: false, remain: 80 },
      ])
      ok(Math.abs(t - 200) < 1e-9, 'tổng credit bỏ acc ban/tắt', String(t))
    }
    for (const a of r.json.accounts) {
      console.log(`       · ${a.nickname} — ${a.remain ?? '?'} credit [${a.enabled ? 'on' : 'off'}]`)
    }
  }
}

{
  const r = await callApi('khong-ton-tai')
  ok(r.json?.ok === false && /không hỗ trợ|unsupported/i.test(r.json.error || ''), 'op lạ bị từ chối')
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

{
  // fast-login pool helpers (isolated temp farmerDir)
  const { addMails, poolRows, removePoolMail } = await import('../lib/renew.js')
  const tmp = mkdtempSync(join(tmpdir(), 'wb-pool-'))
  try {
    mkdirSync(join(tmp, 'src'), { recursive: true })
    writeFileSync(join(tmp, 'src', 'main.py'), '# stub\n')
    const cfg = { farmerDir: tmp }
    const link = 'https://api999api.com/fast-login/?uid=test123'
    const a1 = addMails(cfg, `${link}\na@gmail.com|pw|2FA`)
    ok(a1.ok && a1.added === 2, 'addMails nhận cả link fast-login lẫn email|pass|2fa')
    const a2 = addMails(cfg, link)
    ok(a2.ok && a2.added === 0 && a2.skipped === 1, 'addMails chống trùng link fast-login')
    const rows = poolRows(cfg).rows
    ok(rows.length === 2 && rows[0].hasLink && rows[0].display === link, 'poolRows hiện đúng fast-login')
    const rm = removePoolMail(cfg, rows[0].email)
    ok(rm.ok && rm.removed === 1 && poolRows(cfg).rows.length === 1, 'removePoolMail xoá được dòng fast-login')
  } finally {
    rmSync(tmp, { recursive: true, force: true })
  }
}

{
  // dán tay dòng cookie seller (JSON HTML-escape, value có '|') vào pool
  const { addMails, poolRows } = await import('../lib/renew.js')
  const tmp = mkdtempSync(join(tmpdir(), 'wb-pool-ck-'))
  try {
    mkdirSync(join(tmp, 'src'), { recursive: true })
    writeFileSync(join(tmp, 'src', 'main.py'), '# stub\n')
    const cookie = JSON.stringify([
      { domain: '.google.com', name: 'SID', value: 'a|s.TR' },
      { domain: '.google.com', name: 'HSID', value: 'b|s.youtube:g.a000' },
    ]).replace(/"/g, '&quot;')
    const line = `ck@gmail.com|pw|2FA|${cookie}|https://api999api.com/fast-login/?uid=ck1`
    const cfg = { farmerDir: tmp }
    const r = addMails(cfg, line)
    ok(r.ok && r.added === 1, 'addMails nhận dòng cookie seller (HTML-escape + | trong value)')
    const rows = poolRows(cfg).rows
    ok(rows.length === 1 && rows[0].hasCookie && rows[0].hasLink && rows[0].display === 'ck@gmail.com',
      'poolRows thấy cookie + link')
    const raw = readFileSync(join(tmp, 'data', 'gmail_pool.txt'), 'utf8').trim()
    const cols = raw.split('|')
    ok(cols.length === 5, 'pool line giữ đúng 5 trường (cookie base64)')
    const decoded = JSON.parse(Buffer.from(cols[3], 'base64').toString('utf8'))
    ok(decoded.length === 2 && decoded[0].value === 'a|s.TR', 'cookie round-trip base64 nguyên vẹn')
  } finally {
    rmSync(tmp, { recursive: true, force: true })
  }
}

console.log(`\n${pass} pass, ${fail} fail`)
process.exitCode = fail ? 1 : 0
// để các socket fetch đóng hẳn trước khi thoát (tránh assert libuv trên Windows)
setTimeout(() => process.exit(process.exitCode), 120)
