/**
 * Nghiệp vụ: trạng thái, đăng ký acc mới, mua mail, proxy.
 * Tất cả gọi xuống engine (Python) đã đóng gói trong plugin.
 */
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { tf } from './i18n.js'
import { appendFileSync, existsSync, mkdirSync, readFileSync, readdirSync, unlinkSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import {
  accounts, totalCredit, engineDir, farmerDir, ensureHub, runPython, syncFiles,
  mcpBalance, apiKeyOf,
} from './engine.js'

const META_FILES = new Set(['settings.json', 'model.json', 'active_realm.json',
  'model_windows.json', 'autorenew.json', 'ref_usage.json'])

/**
 * Đọc trạng thái TRỰC TIẾP từ file account của hub — không gọi HTTP, không chạm
 * upstream. Dùng cho panel để trang mở tức thì; số liệu là bản hub ghi gần nhất.
 */
export function quickStatus(cfg) {
  const dir = engineDir(cfg)
  if (!dir) return { ok: false, error: tf(cfg.lang, 'không có engine dir'), accounts: [], total: 0, best: 0 }
  const accountsDir = join(dir, 'accounts')
  const rows = []
  let names = []
  try { names = readdirSync(accountsDir) } catch { names = [] }
  for (const name of names) {
    if (!name.endsWith('.json') || name.startsWith('_') || META_FILES.has(name)) continue
    try {
      const d = JSON.parse(readFileSync(join(accountsDir, name), 'utf8'))
      if (!d || !d.uid) continue
      const c = d.credits || {}
      rows.push({
        uid: d.uid,
        nickname: d.nickname || '',
        realm: d.realm || '',
        platform: d.platform || '',
        enabled: d.enabled !== false,
        banned: !!d.accountBanned,
        needRelogin: !!d.needRelogin,
        expiresIn: '',
        remain: typeof c.remain === 'number' ? c.remain : null,
        size: typeof c.size === 'number' ? c.size : null,
        percent: c.remain_percent || null,
        packages: [],
      })
    } catch { /* bỏ file hỏng */ }
  }
  const usable = rows.filter((r) => r.enabled && !r.banned)
  const total = usable.reduce((sum, r) => sum + (typeof r.remain === 'number' ? r.remain : 0), 0)
  const minCredits = Number(cfg.minCredits) || 10
  return {
    ok: true, source: 'disk', accounts: rows, total, best: total, minCredits,
    below: total < minCredits, hubUrl: cfg.hubUrl,
  }
}

export async function status(cfg) {
  const up = await ensureHub(cfg)
  if (!up.ok) return { ok: false, error: up.error, accounts: [], total: 0, best: 0 }
  const minCredits = Number(cfg.minCredits) || 10

  const r = await accounts(cfg)
  if (r.ok) {
    const total = totalCredit(r.accounts)
    return {
      ok: true, source: 'panel', accounts: r.accounts, total, best: total, minCredits,
      below: total < minCredits, started: up.started, hubUrl: cfg.hubUrl,
    }
  }

  // panel trượt (hub đang bận/ghi file) -> thử lại 1 lần, rồi rơi về đọc đĩa.
  // KHÔNG rơi thẳng về MCP: MCP không có danh sách tài khoản, UI sẽ mất bảng.
  await new Promise((res) => setTimeout(res, 400))
  const r2 = await accounts(cfg)
  if (r2.ok) {
    const total = totalCredit(r2.accounts)
    return {
      ok: true, source: 'panel', accounts: r2.accounts, total, best: total, minCredits,
      below: total < minCredits, started: up.started, hubUrl: cfg.hubUrl,
    }
  }

  const disk = quickStatus(cfg)
  if (disk.ok) {
    return { ...disk, source: 'disk', started: up.started, warning: 'panel: ' + (r.error || r2.error) }
  }

  const bal = await mcpBalance(cfg)
  if (bal.ok) {
    return {
      ok: true, source: 'mcp', accounts: [], total: bal.balance, best: bal.balance, minCredits,
      below: bal.balance < minCredits, started: up.started, hubUrl: cfg.hubUrl,
      accountsEnabled: bal.accountsEnabled,
      warning: tf(cfg.lang, 'không đọc được danh sách tài khoản: {0}', [(r.error || r2.error)]),
    }
  }
  return { ok: false, error: r.error || r2.error || bal.error, accounts: [], total: 0, best: 0 }
}

function poolPath(cfg) {
  const dir = farmerDir(cfg)
  if (!dir) return ''
  const p = join(dir, cfg.accountsFile || 'data/accounts_pool.txt')
  mkdirSync(join(dir, 'data'), { recursive: true })
  return p
}

/** Nạp danh sách acc dạng email|password|2FA (mỗi dòng một acc). */
export function addAccounts(cfg, text) {
  const p = poolPath(cfg)
  if (!p) return { ok: false, error: tf(cfg.lang, 'không có farmer dir') }
  const lines = String(text || '')
    .split(/\r?\n/)
    .map((l) => l.replace(/\ufeff/g, '').trim())
    .filter((l) => l && !l.startsWith('#') && l.includes('|'))
  if (!lines.length) return { ok: false, error: tf(cfg.lang, 'không có dòng hợp lệ (email|password|2FA)') }
  const bad = lines.filter((l) => l.split('|').filter(Boolean).length < 2)
  appendFileSync(p, '\n' + lines.join('\n') + '\n', 'utf8')
  return { ok: true, added: lines.length - bad.length, file: p, skipped: bad.length }
}

export function poolList(cfg) {
  const p = poolPath(cfg)
  if (!p || !existsSync(p)) return []
  return readFileSync(p, 'utf8')
    .split(/\r?\n/)
    .map((l) => l.replace(/\ufeff/g, '').trim())
    .filter((l) => l && !l.startsWith('#'))
    .map((l) => l.split('|')[0])
}

/** Định danh giả ổn định cho dòng chỉ có fast-login link. */
function syntheticFastLoginEmail(url) {
  const h = createHash('sha1').update(String(url || '').trim()).digest('hex').slice(0, 12)
  return `fastlogin-${h}@fastlogin.local`
}

/**
 * Tách khối cookie JSON khỏi 1 dòng dán tay.
 *
 * Seller dạng cookie trả cookie JSON HTML-escape (`&quot;`) và giá trị
 * cookie có chứa `|` (`s.TR`, `s.youtube:g.a000...`). `split('|')` cắt nát JSON
 * nên phải lấy nguyên khối `[{...}]` trước, phần còn lại mới chia trường.
 */
function splitCookieBlob(raw) {
  const s = String(raw || '')
  // Ưu tiên dạng escape: '[{&quot;' phải khớp trước '{' trơn.
  for (const opener of ['[{&quot;', '{&quot;', '[{', '{']) {
    const i = s.indexOf(opener)
    if (i < 0) continue
    const closer = opener.startsWith('[') ? ']' : '}'
    const j = s.lastIndexOf(closer)
    if (j <= i) continue
    const tail = s.slice(j + 1).replace(/^\|/, '')
    return { blob: s.slice(i, j + 1), rest: `${s.slice(0, i)}|${tail}` }
  }
  return { blob: '', rest: s }
}

function normalizeCookieText(blob) {
  let t = String(blob || '').trim()
  if (t.includes('&quot;') || t.includes('&#34;') || t.includes('&amp;')) {
    t = t.replace(/&quot;/g, '"').replace(/&#34;/g, '"').replace(/&amp;/g, '&')
  }
  if (t.length >= 2 && t[0] === '"' && t[t.length - 1] === '"') {
    try {
      const inner = JSON.parse(t)
      if (typeof inner === 'string') t = inner
    } catch { /* để nguyên */ }
  }
  return t
}

/** Ghi cookie vào pool dưới dạng base64 (pool line: email|pass|totp|cookie_b64|link). */
function encodeCookieForPool(cookie) {
  const c = String(cookie || '').trim()
  if (!c) return ''
  if (c.startsWith('[') || c.startsWith('{') || c.includes('=') || c.includes(';')) {
    return Buffer.from(c, 'utf8').toString('base64')
  }
  return c // đã là base64
}

function parsePoolEntry(raw) {
  const line = String(raw || '').replace(/^\uFEFF/, '').trim()
  if (!line || line.startsWith('#')) return null
  if (/^https?:\/\//i.test(line) && !line.includes('|')) {
    return {
      email: syntheticFastLoginEmail(line),
      pass: '',
      totp: '',
      cookie: '',
      link: line,
    }
  }
  const { blob, rest } = splitCookieBlob(line)
  const parts = rest.split('|').map((x) => x.trim())
  let email = parts[0] || ''
  const pass = parts[1] || ''
  const totp = parts[2] || ''
  let cookie = blob ? normalizeCookieText(blob) : (parts[3] || '')
  let link = parts[4] || ''
  if (/^https?:\/\//i.test(cookie) && !link) {
    link = cookie
    cookie = ''
  }
  if (!email && /^https?:\/\//i.test(link)) email = syntheticFastLoginEmail(link)
  if (!email.includes('@') && !/^https?:\/\//i.test(link)) return null
  return { email, pass, totp, cookie, link }
}

/** Danh sách gmail/link trong pool (không lộ pass/2fa/cookie, chỉ cho biết có hay không). */
export function poolRows(cfg) {
  const dir = farmerDir(cfg)
  if (!dir) return { ok: false, error: tf(cfg.lang, 'không có farmer dir'), rows: [] }
  const file = join(dir, 'data', 'gmail_pool.txt')
  const rows = []
  if (existsSync(file)) {
    for (const l of readFileSync(file, 'utf8').split(/\r?\n/)) {
      const e = parsePoolEntry(l)
      if (!e) continue
      const isFast = e.email.toLowerCase().endsWith('@fastlogin.local') && !!e.link
      rows.push({
        email: e.email,
        display: isFast ? e.link : e.email,
        hasPass: !!e.pass,
        has2fa: !!e.totp,
        hasCookie: !!e.cookie,
        hasLink: !!e.link,
        link: e.link,
      })
    }
  }
  return { ok: true, rows, file }
}

/** Xoá 1 gmail hoặc fast-login link khỏi pool. */
export function removePoolMail(cfg, email) {
  const dir = farmerDir(cfg)
  if (!dir) return { ok: false, error: tf(cfg.lang, 'không có farmer dir') }
  const file = join(dir, 'data', 'gmail_pool.txt')
  const want = String(email || '').trim().toLowerCase()
  if (!want) return { ok: false, error: tf(cfg.lang, 'thiếu email') }
  if (!existsSync(file)) return { ok: false, error: tf(cfg.lang, 'chưa có file pool') }

  const keep = []
  let removed = 0
  for (const l of readFileSync(file, 'utf8').split(/\r?\n/)) {
    const line = l.replace(/^\uFEFF/, '')
    const e = parsePoolEntry(line)
    if (e && (e.email.toLowerCase() === want || (e.link && e.link.toLowerCase() === want))) {
      removed++
      continue
    }
    keep.push(line)
  }
  if (removed) writeFileSync(file, keep.join('\n').replace(/\n+$/, '') + '\n', 'utf8')
  return { ok: true, removed }
}

/**
 * Thêm Gmail thủ công vào pool. Mỗi dòng: email|pass|2fa|cookie|link (các field
 * sau tuỳ chọn) hoặc 1 URL fast-login. Bỏ dòng trùng email/link và dòng không hợp lệ.
 */
export function addMails(cfg, text) {
  const dir = farmerDir(cfg)
  if (!dir) return { ok: false, error: tf(cfg.lang, 'không có farmer dir') }
  const file = join(dir, 'data', 'gmail_pool.txt')
  mkdirSync(join(dir, 'data'), { recursive: true })

  const existing = new Set()
  if (existsSync(file)) {
    for (const l of readFileSync(file, 'utf8').split(/\r?\n/)) {
      const e = parsePoolEntry(l)
      if (!e) continue
      existing.add(e.email.toLowerCase())
      if (e.link) existing.add(e.link.toLowerCase())
    }
  }

  const rows = String(text || '').split(/\r?\n/).map((x) => x.trim()).filter(Boolean)
  const add = []
  let skipped = 0
  for (const line of rows) {
    const e = parsePoolEntry(line)
    if (!e) { skipped++; continue }
    const ek = e.email.toLowerCase()
    const lk = e.link ? e.link.toLowerCase() : ''
    if (existing.has(ek) || (lk && existing.has(lk))) { skipped++; continue }
    existing.add(ek)
    if (lk) existing.add(lk)
    if (e.cookie || e.link) add.push([e.email, e.pass, e.totp, encodeCookieForPool(e.cookie), e.link].join('|'))
    else add.push([e.email, e.pass, e.totp].join('|'))
  }
  if (add.length) appendFileSync(file, add.join('\n') + '\n', 'utf8')
  return { ok: true, added: add.length, skipped, file }
}

/** Thuê mail qua api999api.com (gmail_v3) rồi nạp vào pool. */
export async function buyMail(cfg, amount = 1, productOverride = '') {
  const dir = farmerDir(cfg)
  if (!dir) return { ok: false, error: tf(cfg.lang, 'không có farmer dir') }
  if (!cfg.mail?.apiKey) return { ok: false, error: tf(cfg.lang, 'chưa cấu hình mail.apiKey') }
  const product = String(productOverride || cfg.mail.product || '466').trim() || '466'
  const r = await runPython(cfg,
    ['-m', 'src.main', 'buy-mail', '--product', product,
      '--amount', String(amount)],
    { cwd: dir, timeoutMs: 180000, env: { API999_KEY: cfg.mail.apiKey } })
  return { ok: r.code === 0, out: r.out, code: r.code }
}

/** Chạy toàn bộ quy trình renew: mua mail (nếu cần) -> ref signup + active -> hub login. */
/**
 * Farmer dùng user-data-dir riêng cho từng Gmail. Nếu một lần chạy trước bị bỏ
 * dở, Chromium còn sống sẽ giữ khoá profile -> lần chạy sau đứng chờ vô hạn
 * (nhìn như "treo ở bước 1"). Dọn sạch trước khi chạy.
 */
function killStaleBrowsers(farmerPath) {
  if (process.platform !== 'win32' || !farmerPath) return 0
  const escaped = farmerPath.replace(/'/g, "''")
  const ps = [
    "$p = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue",
    `| Where-Object { $_.Name -match 'chrome|chromium' -and $_.CommandLine -like '*${escaped}*' }`,
  ].join(' ')
  const script = ps.replace('\n', ' ') + ' | ForEach-Object { try { Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop; 1 } catch {} }'
  try {
    const out = execFileSync('powershell', ['-NoProfile', '-NonInteractive', '-Command', script],
      { timeout: 20000, windowsHide: true, encoding: 'utf8' })
    return (out.match(/1/g) || []).length
  } catch {
    return 0
  }
}

export async function renew(cfg, { log = () => {}, force = false, onData } = {}) {
  const dir = engineDir(cfg)
  if (!dir) return { ok: false, error: tf(cfg.lang, 'không có engine dir') }
  const up = await ensureHub(cfg)
  if (!up.ok) return { ok: false, error: up.error }
  syncFiles(cfg)

  const env = { WB_PANEL_PASSWORD: cfg.panelPassword || '' }
  if (cfg.mail?.apiKey) env.API999_KEY = cfg.mail.apiKey

  const farmerPath = farmerDir(cfg)
  if (farmerPath) {
    try {
      const { ensureFarmerDeps } = await import('./engine.js')
      const dep = await ensureFarmerDeps(cfg, log)
      if (!dep.ok) return { ok: false, error: tf(cfg.lang, 'thiếu thư viện farmer: {0}', [(dep.out || '').slice(-300)]) }
    } catch (e) {
      log('[deps] bỏ qua kiểm tra: ' + String(e))
    }
  }
  if (farmerPath) {
    const killed = killStaleBrowsers(farmerPath)
    if (killed) log('[renew] dọn ' + killed + ' browser cũ giữ khoá profile')
  }

  const args = ['wb_autorenew.py', 'renew']
  if (force) args.push('--force')
  log('[renew] chạy wb_autorenew.py renew' + (force ? ' --force' : ''))
  const r = await runPython(cfg, args, { cwd: dir, timeoutMs: 1200000, env, onData })
  const ok = r.code === 0 && /hub đã nhận account|đã nhận account|OK|ref signup OK/.test(r.out)
  return { ok, code: r.code, out: r.out }
}

/**
 * Chạy renew ở NỀN. Đăng ký thật mất vài phút (mua mail → signup → chat Max →
 * hub nhận acc), nếu để request treo thì UI đứng im như "không làm gì".
 */
let RENEW_JOB = null

export function renewState() {
  if (!RENEW_JOB) return { running: false, out: '', startedAt: 0 }
  return { running: RENEW_JOB.running, out: RENEW_JOB.out.slice(-4000), startedAt: RENEW_JOB.startedAt }
}

export function startRenew(cfg) {
  if (RENEW_JOB && RENEW_JOB.running) return { ok: true, running: true, out: tf(cfg.lang, 'đang đăng ký (chạy nền)…') }
  RENEW_JOB = { running: true, out: '', startedAt: Date.now() }
  // luôn kết thúc bằng xuống dòng: đầu ra của python được nối trực tiếp vào sau
  const push = (m) => {
    if (RENEW_JOB.out && !RENEW_JOB.out.endsWith('\n')) RENEW_JOB.out += '\n'
    RENEW_JOB.out += m + '\n'
  }
  push('[renew] bắt đầu ' + new Date().toLocaleTimeString())
  renew(cfg, { force: true, log: push, onData: (chunk) => { RENEW_JOB.out += chunk } })
    .then((r) => {
      if (r && r.out) push(r.out)
      push(r && r.ok ? '[renew] XONG' : ('[renew] LỖI: ' + ((r && (r.error || r.out)) || 'không rõ')))
    })
    .catch((e) => push('[renew] LỖI: ' + String(e)))
    .finally(() => { RENEW_JOB.running = false })
  return { ok: true, running: true, out: tf(cfg.lang, 'đã bắt đầu đăng ký (chạy nền)…') }
}

export async function proxyCheck(cfg) {
  const dir = farmerDir(cfg)
  if (!dir) return { ok: false, error: tf(cfg.lang, 'không có farmer dir') }
  syncFiles(cfg)
  const r = await runPython(cfg, ['-m', 'src.main', 'check-proxies'],
    { cwd: dir, timeoutMs: 180000 })
  return { ok: r.code === 0, out: r.out }
}

/** Bật/tắt một account trong hub (dùng khi muốn ép fallback sang acc khác). */
export async function setAccountEnabled(cfg, uid, enabled) {
  const { panelApi } = await import('./engine.js')
  return panelApi(cfg, '/accounts/set', { method: 'POST', body: { uid, enabled } })
}

export async function removeAccount(cfg, uid) {
  const { panelApi, engineDir } = await import('./engine.js')
  const { update } = await import('./config.js')
  const id = String(uid || '').trim()
  if (!id) return { ok: false, error: tf(cfg.lang, 'thiếu uid') }

  const r = await panelApi(cfg, '/accounts/delete', { method: 'POST', body: { uid: id } })

  // Hub có thread nền (usage-warmup/pricing) vẫn giữ tham chiếu account và có thể
  // ghi lại file sau khi xoá -> xoá file 3 lần để thắng race. Không đánh dấu
  // tombstone: danh sách hiển thị luôn lấy đúng những gì hub đang có.
  const dropFile = () => {
    const dir = engineDir(cfg)
    if (!dir) return
    try {
      const p = join(dir, 'accounts', id + '.json')
      if (existsSync(p)) unlinkSync(p)
    } catch { /* bỏ qua */ }
  }
  dropFile()
  setTimeout(dropFile, 400)
  setTimeout(dropFile, 1500)

  return { ok: r.ok, error: r.error, deleted: r.ok }
}

export async function refreshCredits(cfg) {
  const { panelApi } = await import('./engine.js')
  // /accounts/refresh chỉ gia hạn OAuth token; muốn số credit mới từ upstream
  // phải gọi /accounts/credits (hub quét toàn bộ account, có pacing).
  return panelApi(cfg, '/accounts/credits', { method: 'POST', body: {} })
}

/**
 * Xuất account (kèm token) thành 1 document JSON dùng được ở máy khác.
 * `uids` rỗng/không truyền = xuất tất cả.
 */
export async function exportAccounts(cfg, uids) {
  const { panelApi } = await import('./engine.js')
  const r = await panelApi(cfg, '/accounts/export')
  if (!r.ok) return { ok: false, error: r.error }
  const doc = r.data || {}
  const list = Array.isArray(doc.accounts) ? doc.accounts : []
  const want = Array.isArray(uids) ? uids.filter(Boolean).map(String) : []
  if (!want.length) return { ok: true, doc, count: list.length }
  const picked = list.filter((a) => want.includes(String(a.uid)))
  return {
    ok: true,
    count: picked.length,
    doc: {
      format: doc.format, version: doc.version,
      exportedAt: doc.exportedAt || new Date().toISOString(),
      count: picked.length, accounts: picked,
    },
  }
}

/** Nhập từ file JSON (chấp nhận cả document của hub lẫn mảng account thuần). */
export async function importAccounts(cfg, doc) {
  const { panelApi } = await import('./engine.js')
  let rows = doc
  if (doc && !Array.isArray(doc)) rows = doc.accounts || doc.data || doc.list
  if (!Array.isArray(rows) || !rows.length) {
    return { ok: false, error: tf(cfg.lang, 'file không có danh sách account (cần mảng hoặc {accounts:[...]})') }
  }
  const r = await panelApi(cfg, '/accounts/import', { method: 'POST', body: rows })
  if (!r.ok) return { ok: false, error: r.error }

  return { ok: true, imported: rows.length, result: r.data }
}

/** Bắt đầu đăng nhập WorkBuddy bằng trình duyệt: trả authUrl + state để poll. */
export async function loginStart(cfg) {
  const { panelApi } = await import('./engine.js')
  const r = await panelApi(cfg, '/accounts/login/start',
    { method: 'POST', body: { platform: 'CLI', realm: 'intl' } })
  if (!r.ok) return { ok: false, error: r.error }
  return { ok: true, state: r.data.state, url: r.data.authUrl || r.data.url, raw: r.data }
}

/** Hỏi hub xem đăng nhập xong chưa. */
export async function loginPoll(cfg, state) {
  const { panelApi } = await import('./engine.js')
  const r = await panelApi(cfg, `/accounts/login/poll?state=${encodeURIComponent(state)}`)
  if (!r.ok) return { ok: false, error: r.error }
  const d = r.data || {}
  const done = !!(d.ok || d.account || d.nickname || d.done)
  return { ok: true, done, account: d.account || null, raw: d }
}

export async function loginCancel(cfg, state) {
  const { panelApi } = await import('./engine.js')
  return panelApi(cfg, '/accounts/login/cancel', { method: 'POST', body: { state } })
}

/** Ghi danh sách proxy vào farmer + bật/tắt. */
export function setProxies(cfg, list, enabled) {
  const dir = farmerDir(cfg)
  const clean = (list || []).map((s) => String(s).trim()).filter(Boolean)
  if (dir) {
    writeFileSync(join(dir, 'data', 'proxies.txt'), clean.join('\n') + (clean.length ? '\n' : ''), 'utf8')
  }
  return { ok: true, count: clean.length, enabled: !!enabled }
}

/** `host:port:user:pass` -> `http://user:pass@host:port` (dạng hub hiểu). */
export function toProxyUrl(raw) {
  const s = String(raw || '').trim()
  if (!s) return ''
  if (/^[a-z]+:\/\//i.test(s)) return s
  const p = s.split(':')
  if (p.length === 4) return `http://${encodeURIComponent(p[2])}:${encodeURIComponent(p[3])}@${p[0]}:${p[1]}`
  if (p.length === 2) return `http://${p[0]}:${p[1]}`
  return s
}

/**
 * Đưa proxy vào hub dưới dạng proxy slot rồi gắn vào từng account.
 * Nhờ vậy MỌI request upstream của app (chat, credit, media...) đi qua proxy,
 * không chỉ riêng lúc đăng ký.
 */
export async function applyProxyToHub(cfg, list, enabled) {
  const { panelApi } = await import('./engine.js')
  const clean = (list || []).map((s) => String(s).trim()).filter(Boolean)
  if (!clean.length) {
    const r = await panelApi(cfg, '/proxy/slots/save', { method: 'POST', body: { slots: [] } })
    return { ok: r.ok, error: r.error, slots: 0, bound: 0 }
  }
  const slots = clean.map((raw, i) => ({
    id: 'wb' + (i + 1),
    name: 'workbuddy ' + (i + 1),
    url: toProxyUrl(raw),
    enabled: true,
  }))
  const saved = await panelApi(cfg, '/proxy/slots/save', { method: 'POST', body: { slots } })
  if (!saved.ok) return { ok: false, error: saved.error, slots: 0, bound: 0 }

  const accs = quickStatus(cfg).accounts || []
  let bound = 0
  for (let i = 0; i < accs.length; i++) {
    const slotId = enabled ? slots[i % slots.length].id : ''
    const r = await panelApi(cfg, '/accounts/set',
      { method: 'POST', body: { uid: accs[i].uid, proxySlot: slotId } })
    if (r.ok && slotId) bound++
  }
  return { ok: true, slots: slots.length, bound }
}
