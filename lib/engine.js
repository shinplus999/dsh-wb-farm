/**
 * Engine: điều khiển hub WorkBuddy (Python, OpenAI-compatible) và đồng bộ file cấu hình.
 *
 * Hub là sidecar Python (wb_proxy) — plugin không nhúng lại logic proxy, chỉ:
 *   · bật/tắt tiến trình
 *   · đọc credit qua HTTP (panel token)
 *   · ghi file cấu hình mà hub/farmer đọc (autorenew.json, gmail_pool, proxies)
 */
import { randomBytes } from 'node:crypto'
import { spawn } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { load, update } from './config.js'

const HERE = dirname(fileURLToPath(import.meta.url))
export const PLUGIN_ROOT = join(HERE, '..')

export function engineDir(cfg) {
  if (cfg?.hubDir && existsSync(join(cfg.hubDir, 'wb_proxy.py'))) return cfg.hubDir
  const bundled = join(PLUGIN_ROOT, 'engine', 'wb')
  if (existsSync(join(bundled, 'wb_proxy.py'))) return bundled
  return ''
}

/** Python của hub: ưu tiên bản nhúng trong plugin, không cần Python hệ thống. */
export function resolvePython(cfg) {
  const bundled = join(PLUGIN_ROOT, 'engine', 'python', 'python.exe')
  if (existsSync(bundled)) return bundled
  return (cfg && cfg.python) || 'python'
}

/**
 * Thư mục farmer. `cfg.farmerDir` cho phép dùng farmer có sẵn (kèm pool gmail đã
 * mua); nếu không đặt thì dùng bản nhúng trong plugin. Trước đây luôn dùng bản
 * nhúng -> pool gmail rỗng -> mỗi lần đăng ký lại mua mail mới (tốn tiền).
 */
export function farmerDir(cfg) {
  const custom = cfg && cfg.farmerDir
  if (custom && existsSync(join(custom, 'src', 'main.py'))) return custom
  const bundled = join(PLUGIN_ROOT, 'engine', 'farmer')
  return existsSync(join(bundled, 'src', 'main.py')) ? bundled : ''
}

/**
 * Python cho farmer (cần yaml + patchright -> thường là Python hệ thống).
 * KHÔNG được để nguyên 'python': hub chạy bằng Python nhúng, mà CreateProcess
 * của Windows tìm python.exe trong thư mục của process TRƯỚC PATH, nên farmer
 * sẽ bị chạy bằng python nhúng và chết với "No module named 'yaml'".
 */
/**
 * Thư viện farmer cần (patchright, yaml, pyotp, httpx, rich, playwright).
 * Máy mới cài plugin chưa có -> tự pip install vào Python nhúng ngay lần đầu.
 * Trả về { ok, installed, out }.
 */
/** Khoá API key của hub (đọc từ settings.json của engine). */
export function hubApiKey(cfg) {
  try {
    const f = join(engineDir(cfg), 'accounts', 'settings.json')
    if (!existsSync(f)) return ''
    const j = JSON.parse(readFileSync(f, 'utf8'))
    const k = (j.api_keys || []).find((x) => x.enabled !== false)
    return k ? k.key || '' : ''
  } catch {
    return ''
  }
}

/** Cặp free -> paid cho các model free không có hậu tố "-free". */
const FREE_FAMILY = {
  hy3: 'hy4std',
  'deepseek-v4.1-flash': 'deepseek-v4.1-flash-sg',
}

/**
 * Bật chuỗi hạ cấp "dùng hết free mới sang paid" trong hub.
 *
 * Với mỗi model có credits = x0.00 (free), tìm bản paid tương ứng:
 *   - id kết thúc bằng "-free"  -> bỏ hậu tố (hy4flash-free -> hy4flash)
 *   - còn lại                   -> bảng FREE_FAMILY
 * Chỉ đưa vào chuỗi khi model đích thật sự tồn tại trong danh sách.
 * auto_chain: hết free thì hub tự thử các model free khác trước khi sang paid.
 */
export async function applyModelFallback(cfg, log = () => {}) {
  if (cfg.fallbackFree === false) {
    const r = await panelApi(cfg, '/settings/save', {
      method: 'POST',
      body: { model_fallback: { enabled: false } },
    })
    log('[fallback] đã tắt (free -> paid)')
    return { ok: r.ok, disabled: true }
  }

  let models = []
  try {
    const key = hubApiKey(cfg)
    const r = await getJson(`${cfg.hubUrl}/v1/models`, {
      headers: key ? { Authorization: 'Bearer ' + key } : {},
    })
    models = (r.json?.data || []).map((m) => ({
      id: String(m.id || ''),
      credits: String(m.credits || ''),
    }))
  } catch (e) {
    log('[fallback] không đọc được danh sách model: ' + String(e))
  }

  // Không đọc được danh sách model thì GIỮ NGUYÊN cấu hình cũ trong hub.
  // (Từng ghi đè chains={} khi /v1/models trả 401 -> mất sạch chuỗi.)
  if (!models.length) {
    log('[fallback] không đọc được /v1/models — giữ nguyên cấu hình cũ')
    return { ok: false, error: 'không đọc được danh sách model' }
  }

  const ids = new Set(models.map((m) => m.id))
  const chains = {}
  for (const m of models) {
    if (!m.id || m.credits !== 'x0.00') continue
    let target = ''
    if (m.id.endsWith('-free')) target = m.id.slice(0, -'-free'.length)
    else if (FREE_FAMILY[m.id]) target = FREE_FAMILY[m.id]
    if (target && ids.has(target) && target !== m.id) chains[m.id] = [target]
  }

  const body = {
    model_fallback: {
      enabled: true,
      // CHỈ hạ cấp trong cùng dòng model (free -> paid của chính nó).
      // auto_chain=true sẽ nhảy sang model free khác hãng (vd deepseek -> hy4)
      // khi bản paid cùng dòng cũng cạn — không phải hành vi mong muốn.
      auto_chain: false,
      chains,
    },
  }
  const r = await panelApi(cfg, '/settings/save', { method: 'POST', body })
  if (!r.ok) {
    log('[fallback] lưu thất bại: ' + (r.error || ''))
    return { ok: false, error: r.error }
  }
  const n = Object.keys(chains).length
  log(`[fallback] free -> paid: ${n} chuỗi` + (n ? ' (' + Object.keys(chains).join(', ') + ')' : ''))
  return { ok: true, chains }
}

export async function ensureFarmerDeps(cfg, log = () => {}) {
  const farmer = farmerDir(cfg)
  if (!farmer) return { ok: false, error: 'không có farmer dir' }

  const probe = await runPython(cfg, ['-c', 'import patchright, yaml, pyotp, httpx, rich, playwright; print("ok")'],
    { cwd: farmer, timeoutMs: 60000 })
  if (probe.code === 0 && /ok/.test(probe.out)) return { ok: true, installed: false }

  log('[deps] thiếu thư viện farmer -> cài vào Python nhúng (lần đầu, cần mạng)')
  const pkgs = ['patchright', 'PyYAML', 'httpx[socks]', 'pyotp', 'rich', 'playwright']
  const r = await runPython(cfg, ['-m', 'pip', 'install', '--no-warn-script-location', ...pkgs],
    { cwd: farmer, timeoutMs: 900000, onData: (chunk) => log(chunk.trimEnd()) })
  const ok = r.code === 0
  log(ok ? '[deps] đã cài xong thư viện farmer' : '[deps] cài thất bại: ' + (r.out || '').slice(-400))
  return { ok, installed: ok, out: r.out }
}

export function resolveFarmerPython(cfg) {
  const want = (cfg && cfg.python) || 'python'
  if (want.includes('\\') || want.includes('/')) return want
  const exe = process.platform === 'win32' ? want + '.exe' : want
  const selfDir = dirname(process.execPath).toLowerCase()
  const sep = process.platform === 'win32' ? ';' : ':'
  for (const dir of String(process.env.PATH || '').split(sep)) {
    if (!dir) continue
    if (dir.toLowerCase() === selfDir) continue
    const cand = join(dir, exe)
    try { if (existsSync(cand)) return cand } catch { /* bỏ qua */ }
  }
  return want
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

export async function getJson(url, opts = {}) {
  const ctrl = new AbortController()
  const t = setTimeout(() => ctrl.abort(), opts.timeoutMs || 20000)
  try {
    const res = await fetch(url, { ...opts, signal: ctrl.signal })
    const text = await res.text()
    let json = null
    try { json = JSON.parse(text) } catch { /* not json */ }
    return { ok: res.ok, status: res.status, json, text }
  } catch (err) {
    return { ok: false, status: 0, json: null, text: String(err?.message || err) }
  } finally {
    clearTimeout(t)
  }
}

export async function isUp(cfg) {
  const r = await getJson(`${cfg.hubUrl}/health`, { timeoutMs: 4000 })
  return r.ok && !!r.json
}

/** Bật hub nếu chưa chạy. Trả { ok, started, error }. */
export async function ensureHub(cfg, log = () => {}) {
  if (await isUp(cfg)) return { ok: true, started: false }
  const dir = engineDir(cfg)
  if (!dir) return { ok: false, error: 'không tìm thấy engine wb_proxy.py (đặt hubDir trong config)' }
  if (!cfg.autoStart) return { ok: false, error: 'hub chưa chạy và autoStart=false' }

  const port = new URL(cfg.hubUrl).port || '8788'
  const host = new URL(cfg.hubUrl).hostname || '127.0.0.1'
  log(`[engine] khởi động hub ${host}:${port} (cwd=${dir})`)
  const child = spawn(resolvePython(cfg),
    ['-m', 'wb_proxy', '--host', host, '--port', port],
    {
      cwd: dir, detached: true, stdio: 'ignore', windowsHide: true,
      // 403/11140 (account restricted) -> thử tiếp acc khác trong cùng request
      env: { ...process.env, WB_RESTRICTED_403_ROTATE_MAX: process.env.WB_RESTRICTED_403_ROTATE_MAX || '5' },
    })
  child.unref()

  for (let i = 0; i < 40; i++) {
    await sleep(500)
    if (await isUp(cfg)) return { ok: true, started: true, pid: child.pid }
  }
  return { ok: false, error: 'hub không lên sau 20s (xem log hub)' }
}

/** Panel token: hub yêu cầu header X-Panel-Token cho mọi route /accounts, /usage. */
const _panelTokens = new Map()

/**
 * Bảo đảm hub có mật khẩu panel riêng, tự sinh — người dùng không phải setup.
 *
 * Hub mới cài dùng mật khẩu mặc định "admin" (wb_settings.DEFAULT_PANEL_PASSWORD).
 * Plugin đăng nhập bằng "admin", đổi sang chuỗi ngẫu nhiên rồi lưu vào config.
 * Lần sau chỉ việc đọc config ra dùng. Nếu mật khẩu trong config vẫn đăng nhập
 * được thì không làm gì.
 */
export async function ensurePanelPassword(cfg, log = () => {}) {
  const stored = cfg.panelPassword || ''

  // 1) đã có mật khẩu trong config: thử xem còn dùng được không
  if (stored) {
    const r = await getJson(`${cfg.hubUrl}/panel/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password: stored }),
    })
    if (r.ok && r.json?.token) {
      _panelTokens.set(`${cfg.hubUrl}|${stored}`, {
        token: r.json.token, exp: Date.now() + 10 * 60 * 1000,
      })
      return { ok: true, changed: false }
    }
  }

  // 2) thử mật khẩu mặc định của hub
  const admin = await getJson(`${cfg.hubUrl}/panel/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ password: 'admin' }),
  })
  if (!admin.ok || !admin.json?.token) {
    return {
      ok: false,
      error: 'panel đã có mật khẩu khác "admin" — nhập mật khẩu panel trong Settings để plugin dùng',
    }
  }

  // 3) đổi sang mật khẩu ngẫu nhiên và lưu lại
  const next = 'wb-' + randomBytes(12).toString('hex')
  const chg = await getJson(`${cfg.hubUrl}/panel/password`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Panel-Token': admin.json.token },
    body: JSON.stringify({ current: 'admin', new: next }),
  })
  if (!chg.ok) return { ok: false, error: chg.json?.error?.message || chg.text.slice(0, 200) }

  update({ panelPassword: next })
  _panelTokens.clear()
  log('[panel] đã tạo mật khẩu panel riêng và lưu vào config (không cần setup tay)')
  return { ok: true, changed: true }
}

/**
 * Token panel được cache theo hub+password. Trước đây mỗi lần gọi panelApi lại
 * login một lần -> polling 3s sinh 1 POST /panel/login liên tục, vừa chậm vừa
 * làm UI giật. Cache 10 phút, 401 thì login lại.
 */
export async function panelToken(cfg, force) {
  let pw = cfg.panelPassword || process.env.WB_PANEL_PASSWORD || ''
  if (!pw) {
    // chưa có -> tự xin mật khẩu mặc định của hub rồi xoay (zero-setup)
    const e = await ensurePanelPassword(cfg)
    if (!e.ok) return { ok: false, error: e.error }
    pw = load().panelPassword || ''
    if (!pw) return { ok: false, error: 'không tạo được mật khẩu panel' }
    cfg = load()
  }
  const key = `${cfg.hubUrl}|${pw}`
  const hit = _panelTokens.get(key)
  if (!force && hit && hit.exp > Date.now()) return { ok: true, token: hit.token, cached: true }

  const r = await getJson(`${cfg.hubUrl}/panel/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ password: pw }),
  })
  const token = r.json?.token
  if (!r.ok || !token) return { ok: false, error: r.json?.error?.message || r.text.slice(0, 200) }
  _panelTokens.set(key, { token, exp: Date.now() + 10 * 60 * 1000 })
  return { ok: true, token }
}

export async function panelApi(cfg, path, { method = 'GET', body } = {}) {
  const call = async (force) => {
    const t = await panelToken(cfg, force)
    if (!t.ok) return { ok: false, error: t.error, status: 0 }
    const r = await getJson(`${cfg.hubUrl}${path}`, {
      method,
      headers: { 'Content-Type': 'application/json', 'X-Panel-Token': t.token },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    if (!r.ok) {
      return { ok: false, error: r.json?.error?.message || r.text.slice(0, 300), status: r.status }
    }
    return { ok: true, data: r.json }
  }
  let res = await call(false)
  // token cũ bị hub xoay vòng/khởi động lại -> login lại đúng 1 lần
  if (!res.ok && (res.status === 401 || res.status === 403)) res = await call(true)
  return res
}

export async function accounts(cfg) {
  const r = await panelApi(cfg, '/accounts/credits')
  if (!r.ok) return { ok: false, error: r.error, accounts: [] }
  const rows = (r.data?.accounts || []).map((a) => ({
    uid: a.uid,
    nickname: a.nickname || '',
    realm: a.realm || '',
    platform: a.platform || '',
    enabled: a.enabled !== false,
    banned: !!a.accountBanned,
    needRelogin: !!a.needRelogin,
    expiresIn: a.expiresIn || '',
    remain: a.credits?.remain ?? null,
    size: a.credits?.size ?? null,
    percent: a.credits?.remain_percent ?? null,
    packages: (a.credits?.packages || []).map((p) => ({
      name: p.name, remain: p.remain, size: p.size, end: p.cycle_end_time,
    })),
  }))
  return { ok: true, accounts: rows }
}

export function totalCredit(rows) {
  const usable = rows.filter((r) => r.enabled && !r.banned)
  return usable.reduce((sum, r) => sum + (typeof r.remain === 'number' ? r.remain : 0), 0)
}

/** Gọi MCP tool của hub (chỉ cần API key, không cần mật khẩu panel). */
export async function mcpCall(cfg, name, args = {}) {
  const key = await apiKeyOf(cfg)
  if (!key) return { ok: false, error: 'không có WORKBUDDY_API_KEY' }
  const r = await getJson(`${cfg.hubUrl}/mcp`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${key}` },
    body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name, arguments: args } }),
    timeoutMs: 30000,
  })
  if (!r.ok) return { ok: false, error: r.json?.error?.message || r.text.slice(0, 200) }
  const res = r.json?.result
  if (res?.isError) return { ok: false, error: res?.content?.[0]?.text || 'tool error' }
  return { ok: true, data: res?.structuredContent ?? res }
}

/** Số dư credit tổng (đọc cache nội bộ của hub, không tốn credit). */
export async function mcpBalance(cfg) {
  const r = await mcpCall(cfg, 'get_credit_balance')
  if (!r.ok) return { ok: false, error: r.error }
  return { ok: true, balance: Number(r.data?.balance ?? 0), accountsEnabled: r.data?.accounts_enabled ?? 0 }
}

/** Đọc API key: env -> ~/.dsh/.credentials.yaml -> settings.json của engine. */
export async function apiKeyOf(cfg) {
  if (process.env.WORKBUDDY_API_KEY) return process.env.WORKBUDDY_API_KEY.trim()
  try {
    const yaml = readFileSync(join(dshHomeDir(), '.credentials.yaml'), 'utf8')
    const m = yaml.match(/^\s*WORKBUDDY_API_KEY:\s*(\S+)\s*$/m)
    if (m) return m[1]
  } catch { /* ignore */ }
  const dir = engineDir(cfg)
  if (dir) {
    try {
      const s = JSON.parse(readFileSync(join(dir, 'accounts', 'settings.json'), 'utf8'))
      const k = (s.api_keys || []).find((x) => x.enabled !== false)
      if (k?.key) return k.key
    } catch { /* ignore */ }
  }
  return ''
}

function dshHomeDir() {
  return process.env.DSH_HOME || join(process.env.USERPROFILE || process.env.HOME || '.', '.dsh')
}

/**
 * Tự cấp API key khi cài lần đầu: tạo key trong hub settings rồi ghi vào
 * ~/.dsh/.credentials.yaml (refs.WORKBUDDY_API_KEY). KHÔNG ghi đè key đang có —
 * ghi đè key đang chạy làm mọi request 401 và chết session.
 */
export function ensureApiKey(cfg) {
  const home = dshHomeDir()
  const credPath = join(home, '.credentials.yaml')
  let yaml = ''
  try { yaml = readFileSync(credPath, 'utf8') } catch { yaml = 'version: 1\nrefs:\n' }
  const existing = yaml.match(/^\s*WORKBUDDY_API_KEY:\s*(\S+)\s*$/m)?.[1]
  if (existing) return { ok: true, key: existing, created: false }

  const dir = engineDir(cfg)
  if (!dir) return { ok: false, error: 'không có engine dir' }
  const settingsPath = join(dir, 'accounts', 'settings.json')
  let settings = null
  try { settings = JSON.parse(readFileSync(settingsPath, 'utf8')) } catch { settings = null }
  if (!settings || !Array.isArray(settings.api_keys)) settings = { api_keys: [] }

  let entry = settings.api_keys.find((k) => k.id === 'harness')
  if (!entry?.key) {
    const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789'
    const bytes = randomBytes(44)
    let key = 'wb-'
    for (const b of bytes) key += alphabet[b % alphabet.length]
    if (entry) entry.key = key
    else {
      entry = {
        id: 'harness', name: 'DeepSeek Harness', key, realm: 'intl', models: [], accounts: [],
        concurrency_limit: 0, daily_token_limit: 0, credit_limit: 0, enabled: true,
        created_at: new Date().toISOString().slice(0, 16).replace('T', ' '), deleted_at: '',
      }
      settings.api_keys.push(entry)
    }
    mkdirSync(dirname(settingsPath), { recursive: true })
    writeFileSync(settingsPath, JSON.stringify(settings, null, 1), 'utf8')
  }

  if (!/^refs:/m.test(yaml)) yaml += '\nrefs:\n'
  yaml = yaml.replace(/^refs:\s*$/m, `refs:\n  WORKBUDDY_API_KEY: ${entry.key}`)
  writeFileSync(credPath, yaml, 'utf8')
  return { ok: true, key: entry.key, created: true, path: credPath }
}

/** Ghi các file mà hub + farmer đọc, từ config plugin. */
export function syncFiles(cfg) {
  const dir = engineDir(cfg)
  if (!dir) return { ok: false, error: 'không có engine dir' }
  const accountsDir = join(dir, 'accounts')
  mkdirSync(accountsDir, { recursive: true })

  const autorenew = {
    enabled: !!cfg.autoRenew,
    min_credits: Number(cfg.minCredits) || 10,
    panel_password: cfg.panelPassword || '',
    farmer_dir: farmerDir(cfg),
    farmer_python: resolveFarmerPython(cfg),
    farmer_signup_accounts: cfg.accountsFile || 'data/accounts_pool.txt',
    farmer_link_accounts: 'data/accounts_link.txt',
    signup_timeout_s: 900,
    login_timeout_s: 300,
    poll_interval_s: 1,
    retry_cooldown_s: 30,
    fail_cooldown_s: 30,
    mail_product: String(cfg.mail?.product || '466'),
    mail_amount: Number(cfg.mail?.amount) || 1,
    ref_max_uses: Number(cfg.refMaxUses) || 5,
  }
  writeFileSync(join(accountsDir, 'autorenew.json'), JSON.stringify(autorenew, null, 1), 'utf8')

  const farmer = farmerDir(cfg)
  if (farmer) {
    const dataDir = join(farmer, 'data')
    mkdirSync(dataDir, { recursive: true })

    // config.yaml là file SỐNG: nó mang ref code của người dùng nên không nằm
    // trong git (đã ignore). Template đi kèm là config.example.yaml — máy mới
    // cài chỉ có template, lần chạy đầu tự nhân bản thành config.yaml.
    try {
      const live = join(farmer, 'config.yaml')
      const example = join(farmer, 'config.example.yaml')
      if (!existsSync(live) && existsSync(example)) {
        writeFileSync(live, readText(example), 'utf8')
      }
    } catch { /* bỏ qua */ }

    // Công tắc proxy của panel phải điều khiển CẢ farmer (lúc đăng ký), không chỉ
    // proxy slot của hub. Trước đây farmer luôn đọc config.yaml riêng nên tắt
    // proxy trong panel mà nó vẫn chạy qua proxy.
    try {
      const yml = join(farmer, 'config.yaml')
      if (existsSync(yml)) {
        let text = readText(yml)
        const want = cfg.proxy?.enabled ? 'true' : 'false'
        if (/proxy:\s*\r?\n\s*enabled:\s*(true|false)/.test(text)) {
          text = text.replace(/(proxy:\s*\r?\n\s*enabled:\s*)(true|false)/, `$1${want}`)
          writeFileSync(yml, text, 'utf8')
        }
      }
    } catch { /* bỏ qua */ }
    if (cfg.refCode) {
      const cfgFile = join(farmer, 'config.yaml')
      if (existsSync(cfgFile)) {
        let text = readText(cfgFile)
        text = text.replace(/(ref_link:\s*").*?(")/, `$1${refLinkOf(cfg)}$2`)
        writeFileSync(cfgFile, text, 'utf8')
      }
    }
    if (cfg.proxy?.enabled && Array.isArray(cfg.proxy.list) && cfg.proxy.list.length) {
      writeFileSync(join(dataDir, 'proxies.txt'), cfg.proxy.list.join('\n') + '\n', 'utf8')
    }
    if (cfg.mail?.apiKey) {
      // farmer đọc env API999_KEY hoặc file data/api999.key (api999api.com gmail_v3)
      writeFileSync(join(dataDir, 'api999.key'), cfg.mail.apiKey, 'utf8')
    }
  }
  return { ok: true, dir }
}

export function refLinkOf(cfg) {
  const code = String(cfg.refCode || '').trim()
  return code ? `https://workbuddy.ai/invite?code=${encodeURIComponent(code)}` : 'https://workbuddy.ai/invite'
}

function readText(p) { return readFileSync(p, 'utf8') }

/** Chạy tiến trình python trong engine/farmer, trả stdout+stderr. */
/** Hub chạy bằng Python nhúng; farmer cần system Python (có patchright). */
function pythonFor(cwd, cfg) {
  const norm = (x) => String(x || '').replace(/\\/g, '/')
  const engine = engineDir(cfg)
  if (engine && cwd && norm(cwd) === norm(engine)) return resolvePython(cfg)
  // farmer: dùng ĐÚNG interpreter mà ensureFarmerDeps đã pip install vào,
  // nếu không thư viện cài vào một python còn hub spawn farmer bằng python khác.
  const farmer = farmerDir(cfg)
  if (farmer && cwd && norm(cwd) === norm(farmer)) return resolveFarmerPython(cfg)
  return (cfg && cfg.python) || 'python'
}

export function runPython(cfg, args, { cwd, timeoutMs = 900000, env, onData } = {}) {
  return new Promise((resolve) => {
    const child = spawn(pythonFor(cwd, cfg), args, {
      cwd,
      env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1', PYTHONUNBUFFERED: '1', ...(env || {}) },
      windowsHide: true,
    })
    let out = ''
    const cap = (b) => {
      const s = b.toString('utf8')
      if (out.length < 400000) out += s
      if (onData) { try { onData(s) } catch { /* bỏ qua */ } }
    }
    child.stdout.on('data', cap)
    child.stderr.on('data', cap)
    const timer = setTimeout(() => { try { child.kill() } catch { /* ignore */ } }, timeoutMs)
    child.on('close', (code) => {
      clearTimeout(timer)
      resolve({ code, out })
    })
    child.on('error', (err) => {
      clearTimeout(timer)
      resolve({ code: -1, out: `${out}\n${err.message}` })
    })
  })
}
