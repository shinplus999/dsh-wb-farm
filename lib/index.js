/**
 * dsh-workbuddy — cordis plugin cho DeepSeek Harness.
 *
 * Việc chính:
 *   1. (qua cordis.patch.yml) khai báo provider `workbuddy` + toàn bộ model cho llm-pi-ai
 *   2. chạy hub sidecar (engine/wb) để phục vụ API OpenAI-compatible
 *   3. công cụ cho agent: trạng thái, thêm acc, đăng ký acc mới, mua mail, proxy
 *   4. bảng điều khiển web tại /workbuddy
 */
import { existsSync, mkdirSync, unlinkSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { load, save, update, configPath, dshHome } from './config.js'
import { ensureHub, ensureApiKey, syncFiles, engineDir, farmerDir } from './engine.js'
import { registerUi } from './ui.js'
import {
  addAccounts, buyMail, poolList, proxyCheck, refreshCredits, renew, setProxies, status,
} from './renew.js'

export const name = 'dsh-workbuddy'
// Chỉ yêu cầu service luôn có. `webServer` không tồn tại ở profile ACP/headless —
// khai required sẽ khiến plugin kẹt "pending (waiting for service: webServer)".
// UI được đăng ký khi service có mặt, thiếu thì bỏ qua.
export const inject = ['tools', 'webServer']

function fmt(n) {
  return typeof n === 'number' ? n.toFixed(2) : '—'
}

function renderStatus(st) {
  if (!st.ok) return `WorkBuddy: LỖI — ${st.error}`
  const lines = []
  lines.push(`WorkBuddy hub: ${st.hubUrl} (${st.started ? 'vừa khởi động' : 'đang chạy'})`)
  lines.push(`Tổng credit: ${fmt(st.total != null ? st.total : st.best)} / ngưỡng ${st.minCredits} → ${st.below ? 'DƯỚI NGƯỠNG' : 'ok'}`)
  lines.push(`Tài khoản (${st.accounts.length}):`)
  for (const a of st.accounts) {
    const credit = a.remain === null ? 'chưa đồng bộ' : fmt(a.remain)
    const flags = [a.enabled ? 'bật' : 'tắt', a.banned ? 'BANNED' : '', a.needRelogin ? 'cần login lại' : '']
      .filter(Boolean).join(', ')
    lines.push(`  · ${a.nickname} — ${credit} credit (${a.percent || '?'}) [${flags}] uid=${a.uid.slice(0, 8)}`)
  }
  const pool = poolList(load()).length
  lines.push(`Pool gmail chờ dùng: ${pool}`)
  return lines.join('\n')
}

const textOut = (desc) => ({
  schema: { type: 'object', additionalProperties: false, properties: { text: { type: 'string' } } },
  render: (_a, v) => [{ type: 'text', text: String(v?.text ?? '') }],
  description: desc,
})

export function apply(ctx, config = {}) {
  const log = (m) => { try { ctx.logger?.info?.(m) } catch { /* ignore */ } }

  // Lần đầu chạy: gieo config từ cordis.patch.yml vào $DSH_HOME/workbuddy/config.json
  if (!existsSync(configPath())) {
    const seed = { ...config }
    delete seed.enabled
    save({ ...load(), ...seed })
    log('[workbuddy] đã tạo config: ' + configPath())
  }

  const cfgNow = () => {
    const stored = load()
    // patch config chỉ dùng làm mặc định; stored là nguồn sự thật
    return { ...stored, hubUrl: stored.hubUrl || config.hubUrl || 'http://127.0.0.1:8788' }
  }

  // tự cấp API key lần đầu (không ghi đè key đang có)
  try {
    const k = ensureApiKey(cfgNow())
    if (k.created) log('[workbuddy] đã tạo WORKBUDDY_API_KEY — khởi động lại dsh để nhận key')
    else if (!k.ok) log('[workbuddy] API key: ' + k.error)
  } catch (err) { log('[workbuddy] ensureApiKey: ' + err) }

  // đồng bộ file cho hub/farmer + bật hub ở nền
  try { syncFiles(cfgNow()) } catch (err) { log('[workbuddy] syncFiles: ' + err) }
  if (config.autoStart !== false) {
    ensureHub(cfgNow(), log).then((r) => {
      if (!r.ok) log('[workbuddy] hub: ' + r.error)
      else if (r.started) log('[workbuddy] hub đã khởi động')
      // mật khẩu panel: tự sinh nếu hub còn dùng mặc định "admin" (zero-setup)
      return import('./engine.js')
        .then(({ ensurePanelPassword }) => ensurePanelPassword(cfgNow(), log))
        .then((p) => {
          if (!p.ok) log('[workbuddy] panel: ' + p.error)
        })
        .then(() => import('./engine.js'))
        .then(({ applyModelFallback }) => applyModelFallback(cfgNow(), (m) => log('[workbuddy] ' + m)))
        .then(() => import('./renew.js'))
        .then(async ({ quickStatus }) => {
          // Cảnh báo lệch nguồn: hub đang phục vụ tập account khác với thư mục
          // engine mà plugin đọc (từng gây "mất acc" + credit sai khi có 2 bản engine).
          const { panelApi } = await import('./engine.js')
          const live = await panelApi(cfgNow(), '/accounts/credits', { method: 'POST', body: {} })
          const disk = quickStatus(cfgNow())
          const nLive = (live.json?.accounts || []).length
          const nDisk = (disk.accounts || []).length
          if (live.ok && nLive !== nDisk) {
            log(`[workbuddy] CẢNH BÁO: hub có ${nLive} acc nhưng đĩa có ${nDisk} acc `
              + '— hai bản engine khác nhau, kiểm tra hubDir')
          }
        })
        .catch((err) => log('[workbuddy] fallback: ' + err))
    }).catch(() => { /* ignore */ })
  }

  let ws = null
  try { ws = ctx.webServer } catch { ws = null }
  if (ws && typeof ws.register === 'function') {
    try {
      registerUi(ctx, log)
      log('[workbuddy] UI gắn vào Settings → WorkBuddy')
    } catch (err) { log('[workbuddy] UI: ' + err) }
  } else {
    log('[workbuddy] profile này không có webServer — UI không khả dụng (tool vẫn chạy)')
  }

  if (!ctx.tools) return

  ctx.tools.register({
    name: 'workbuddy_status',
    description: 'Trạng thái WorkBuddy: hub, credit từng tài khoản, ngưỡng auto-renew, pool gmail.',
    parameters: { type: 'object', additionalProperties: false, properties: {} },
    output: textOut('Bảng trạng thái WorkBuddy.'),
    async execute() {
      const cfg = cfgNow()
      const st = await status(cfg)
      return { text: renderStatus(st) }
    },
  })

  ctx.tools.register({
    name: 'workbuddy_add_accounts',
    description: 'Thêm tài khoản Google vào pool để dùng cho đăng ký tự động. Mỗi dòng: email|password|2FA.',
    parameters: {
      type: 'object', additionalProperties: false,
      properties: { accounts: { type: 'string', description: 'Danh sách, mỗi dòng email|password|2FA' } },
      required: ['accounts'],
    },
    output: textOut('Kết quả thêm tài khoản.'),
    async execute(args) {
      const r = addAccounts(cfgNow(), args?.accounts || '')
      return { text: r.ok ? `Đã thêm ${r.added} tài khoản vào ${r.file}` : `LỖI: ${r.error}` }
    },
  })

  ctx.tools.register({
    name: 'workbuddy_renew',
    description: 'Đăng ký + kích hoạt một tài khoản WorkBuddy mới (dùng ref code nếu có, chat model Max để active), rồi nạp vào hub. Tự thuê mail qua api999api (gmail_v3) nếu pool rỗng và đã cấu hình API key.',
    parameters: { type: 'object', additionalProperties: false, properties: {} },
    output: textOut('Log quá trình đăng ký.'),
    async execute() {
      const cfg = cfgNow()
      const r = await renew(cfg, { log })
      const tail = String(r.out || '').split('\n').slice(-25).join('\n')
      return { text: (r.ok ? 'ĐĂNG KÝ THÀNH CÔNG\n' : 'THẤT BẠI\n') + tail }
    },
  })

  ctx.tools.register({
    name: 'workbuddy_buy_mail',
    description: 'Thuê mail Google từ api999api.com (gmail_v3, theo linked app — mặc định 466 = workbuddy.ai) và nạp vào pool.',
    parameters: {
      type: 'object', additionalProperties: false,
      properties: { amount: { type: 'number', description: 'Số lượng (1-10)' } },
    },
    output: textOut('Log mua mail.'),
    async execute(args) {
      const cfg = cfgNow()
      const r = await buyMail(cfg, Number(args?.amount) || 1)
      return { text: String(r.out || r.error || '').split('\n').slice(-15).join('\n') }
    },
  })

  ctx.tools.register({
    name: 'workbuddy_settings',
    description: 'Đọc hoặc ghi cài đặt WorkBuddy (refCode, minCredits, autoRenew, mail, proxy, panelPassword).',
    parameters: {
      type: 'object', additionalProperties: false,
      properties: {
        patch: { type: 'object', description: 'Các khóa cần đổi; bỏ trống để chỉ đọc' },
      },
    },
    output: textOut('Cài đặt hiện tại.'),
    async execute(args) {
      const cfg = args?.patch && Object.keys(args.patch).length ? update(args.patch) : load()
      if (args?.patch) syncFiles(cfg)
      const safe = { ...cfg, panelPassword: cfg.panelPassword ? '***' : '', mail: { ...cfg.mail, apiKey: cfg.mail?.apiKey ? '***' : '' } }
      return { text: JSON.stringify(safe, null, 2) }
    },
  })

  ctx.tools.register({
    name: 'workbuddy_proxy',
    description: 'Cấu hình proxy xoay cho đăng ký tài khoản, hoặc kiểm tra proxy hiện có.',
    parameters: {
      type: 'object', additionalProperties: false,
      properties: {
        list: { type: 'array', items: { type: 'string' }, description: 'Danh sách host:port:user:pass' },
        enabled: { type: 'boolean' },
        check: { type: 'boolean', description: 'true = chỉ kiểm tra' },
      },
    },
    output: textOut('Kết quả proxy.'),
    async execute(args) {
      const cfg = cfgNow()
      if (args?.check) {
        const r = await proxyCheck(cfg)
        return { text: String(r.out || r.error || '').split('\n').slice(-10).join('\n') }
      }
      if (Array.isArray(args?.list) || typeof args?.enabled === 'boolean') {
        const list = Array.isArray(args?.list) ? args.list : cfg.proxy.list
        const enabled = typeof args?.enabled === 'boolean' ? args.enabled : cfg.proxy.enabled
        setProxies(cfg, list, enabled)
        update({ proxy: { list, enabled } })
        syncFiles(load())
        return { text: `Đã lưu ${list.length} proxy, ${enabled ? 'bật' : 'tắt'}.` }
      }
      return { text: JSON.stringify(cfg.proxy, null, 2) }
    },
  })

  ctx.tools.register({
    name: 'workbuddy_doctor',
    description: 'Tự chẩn đoán WorkBuddy: engine, farmer, API key, hub, model, credit, ref code, api999api, proxy. Chỉ đọc, không sửa.',
    parameters: { type: 'object', additionalProperties: false, properties: {} },
    output: textOut('Bảng chẩn đoán từng lớp.'),
    async execute() {
      const { doctor } = await import('./doctor.js')
      const r = await doctor(cfgNow())
      return { text: r.text }
    },
  })

  log(`[workbuddy] sẵn sàng | engine=${engineDir(cfgNow()) || '(thiếu)'} farmer=${farmerDir(cfgNow()) || '(thiếu)'}`)
}

const plugin = { name, inject, apply }
export default plugin
