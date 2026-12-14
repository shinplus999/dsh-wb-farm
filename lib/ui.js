/**
 * Web panel: GET /workbuddy  (giao diện)  +  POST /workbuddy/api  (JSON).
 * Đăng ký qua ctx.webServer.register — cùng cơ chế dsh-purge dùng.
 */
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { load, update } from './config.js'
import { syncFiles } from './engine.js'
import { tf, trLog } from './i18n.js'
import {
  addAccounts, buyMail, proxyCheck, refreshCredits, removeAccount,
  renew, setAccountEnabled, setProxies, status,
} from './renew.js'

const HERE = dirname(fileURLToPath(import.meta.url))

function sendJson(res, code, obj) {
  const body = JSON.stringify(obj)
  res.writeHead(code, {
    'Content-Type': 'application/json; charset=utf-8',
    'Cache-Control': 'no-store',
    'Content-Length': Buffer.byteLength(body),
  })
  res.end(body)
}

function readBody(req) {
  return new Promise((resolve) => {
    let data = ''
    req.on('data', (c) => { if (data.length < 2_000_000) data += c })
    req.on('end', () => {
      try { resolve(JSON.parse(data || '{}')) } catch { resolve({}) }
    })
    req.on('error', () => resolve({}))
  })
}

async function dispatch(op, body) {
  const cfg = load()
  switch (op) {
    case 'status': {
      // mặc định đọc file account trên đĩa (tức thì). Sau thao tác ghi (bật/tắt,
      // xoá, nhập) hub cần thời gian ghi file -> client gọi lại với live=true.
      const { quickStatus, poolRows } = await import('./renew.js')
      const st = body.live ? await status(cfg) : quickStatus(cfg)
      return { ...st, settings: cfg, pool: poolRows(cfg).rows }
    }
    case 'refresh': {
      // Hỏi upstream từng acc rất chậm (mỗi acc 1 request thật), nên chạy nền:
      // trả lời ngay để UI không treo, số liệu mới sẽ hiện qua nhịp poll.
      refreshCredits(cfg).then(() => {
        try { syncFiles(load()) } catch { /* bỏ qua */ }
      }).catch(() => {})
      const { quickStatus } = await import('./renew.js')
      return {
        ...quickStatus(cfg), settings: cfg, ok: true,
        out: tf(cfg.lang, 'đang cập nhật credit từ upstream… (số liệu tự hiện khi xong)'),
      }
    }
    case 'add-accounts':
      return addAccounts(cfg, body.text)
    case 'renew': {
      const { startRenew } = await import('./renew.js')
      const j = startRenew(cfg)
      return { ok: true, running: true, out: j.out }
    }
    case 'renew-log': {
      const { renewState } = await import('./renew.js')
      const st = renewState()
      return { ok: true, ...st, out: trLog(cfg.lang, st.out) }
    }
    case 'renew-sync': {
      const r = await renew(cfg)
      return { ok: r.ok, out: r.out, error: r.ok ? undefined : (r.error || tf(cfg.lang, 'renew thất bại')) }
    }
    case 'pool-remove': {
      const { removePoolMail, poolRows, quickStatus } = await import('./renew.js')
      const r = removePoolMail(cfg, body.email)
      return {
        ...quickStatus(cfg), settings: cfg, pool: poolRows(cfg).rows,
        ok: r.ok, error: r.error,
        out: r.ok ? tf(cfg.lang, 'đã xoá {0} khỏi pool', [body.email]) : r.error,
      }
    }
    case 'add-mails': {
      const { addMails } = await import('./renew.js')
      const r = addMails(cfg, body.text)
      const { poolRows, quickStatus } = await import('./renew.js')
      return {
        ...quickStatus(cfg), settings: cfg, pool: poolRows(cfg).rows,
        ok: r.ok, error: r.error, added: r.added,
        out: r.ok
          ? tf(cfg.lang, 'đã thêm {0} gmail vào pool', [r.added]) + (r.skipped ? tf(cfg.lang, ' (bỏ {0} dòng trùng/không hợp lệ)', [r.skipped]) : '')
          : r.error,
      }
    }
    case 'buy-mail': {
      const r = await buyMail(cfg, Number(body.amount) || 1, body.product)
      return {
        ...quickStatus(cfg), settings: cfg, pool: poolRows(cfg).rows,
        ok: r.ok, out: r.out, error: r.error,
      }
    }
    case 'save-settings': {
      const rawPatch = { ...(body.patch || {}) }
      // Panel không có ô nhập panelPassword (form gửi panelPassword rỗng) -> không
      // bao giờ ghi đè mật khẩu đang có bằng chuỗi rỗng (gây "missing panel password").
      if (typeof rawPatch.panelPassword === 'string' && !rawPatch.panelPassword.trim()) {
        delete rawPatch.panelPassword
      }
      if (rawPatch.panelPassword) rawPatch.panelPassword = String(rawPatch.panelPassword).trim()
      const next = update(rawPatch)
      syncFiles(next)
      // công tắc "free trước, hết mới sang paid" nằm trong hub -> áp ngay
      let fb = null
      if (Object.prototype.hasOwnProperty.call(body.patch || {}, 'fallbackFree')) {
        const { applyModelFallback } = await import('./engine.js')
        fb = await applyModelFallback(next)
      }
      return {
        ok: true, settings: next, fallback: fb,
        out: fb ? (fb.ok ? tf(cfg.lang, 'đã cập nhật hạ cấp free → paid') : tf(cfg.lang, 'lỗi: {0}', [fb.error || ''])) : '',
      }
    }
    case 'save-proxy': {
      const list = Array.isArray(body.list) ? body.list : []
      setProxies(cfg, list, !!body.enabled)
      const next = update({ proxy: { list, enabled: !!body.enabled } })
      syncFiles(next)
      // áp cho cả traffic upstream của app, không chỉ lúc đăng ký
      const { applyProxyToHub } = await import('./renew.js')
      const applied = await applyProxyToHub(next, list, !!body.enabled)
      return {
        ok: applied.ok, count: list.length, slots: applied.slots, bound: applied.bound,
        error: applied.error,
        out: applied.ok
          ? tf(cfg.lang, 'đã lưu {0} proxy · {1} slot trên hub · gắn {2} tài khoản', [list.length, applied.slots, applied.bound])
          : applied.error,
      }
    }
    case 'check-proxy': {
      const r = await proxyCheck(cfg)
      return { ok: r.ok, out: r.out, error: r.error }
    }
    case 'toggle-account': {
      const r = await setAccountEnabled(cfg, body.uid, !!body.enabled)
      // hub ghi file ngay sau khi đổi; chờ 1 nhịp để bản đọc đĩa khớp trạng thái
      await new Promise((res) => setTimeout(res, 150))
      const { quickStatus } = await import('./renew.js')
      return {
        ...quickStatus(cfg), settings: cfg,
        ok: r.ok, error: r.error,
        out: r.ok ? (body.enabled ? tf(cfg.lang, 'đã bật') : tf(cfg.lang, 'đã tắt')) : r.error,
      }
    }
    case 'remove-account': {
      const r = await removeAccount(cfg, body.uid)
      await new Promise((res) => setTimeout(res, 150))
      const { quickStatus } = await import('./renew.js')
      return { ...quickStatus(cfg), settings: cfg, ok: r.ok, error: r.error, out: r.ok ? tf(cfg.lang, 'đã xoá') : r.error }
    }
    case 'export': {
      const { exportAccounts } = await import('./renew.js')
      const r = await exportAccounts(cfg, Array.isArray(body.uids) ? body.uids : [])
      if (!r.ok) return { ok: false, error: r.error }
      let saved = ''
      try {
        const { writeFileSync, mkdirSync } = await import('node:fs')
        const { join } = await import('node:path')
        const { dshHome } = await import('./config.js')
        const dir = join(dshHome(), 'workbuddy', 'exports')
        mkdirSync(dir, { recursive: true })
        const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19)
        saved = join(dir, `workbuddy-accounts-${stamp}.json`)
        writeFileSync(saved, JSON.stringify(r.doc, null, 1), 'utf8')
      } catch { /* chỉ trả doc */ }
      return { ok: true, doc: r.doc, count: r.count != null ? r.count : (r.doc.accounts || []).length, path: saved }
    }
    case 'import': {
      const { importAccounts } = await import('./renew.js')
      const r = await importAccounts(cfg, body.doc)
      const { quickStatus } = await import('./renew.js')
      const st = quickStatus(cfg)
      return {
        ...st, settings: cfg, ok: r.ok, error: r.error, imported: r.imported,
        out: r.ok ? tf(cfg.lang, 'đã nhập {0} tài khoản', [r.imported]) : r.error,
      }
    }
    case 'login-start': {
      const { loginStart } = await import('./renew.js')
      return loginStart(cfg)
    }
    case 'login-poll': {
      const { loginPoll } = await import('./renew.js')
      return loginPoll(cfg, String(body.state || ''))
    }
    case 'login-cancel': {
      const { loginCancel } = await import('./renew.js')
      const r = await loginCancel(cfg, String(body.state || ''))
      return { ok: r.ok, error: r.error }
    }
    default:
      return { ok: false, error: tf(cfg.lang, 'op không hỗ trợ: {0}', [op]) }
  }
}

export function makeHandlers(log = () => {}) {
  const api = async (req, res) => {
    if (req.method !== 'POST') {
      sendJson(res, 405, { ok: false, error: 'POST only' })
      return
    }
    const remote = req.socket?.remoteAddress || ''
    const loopback = remote === '127.0.0.1' || remote === '::1' || remote === '::ffff:127.0.0.1'
    // `cfg` phải nạp TRƯỚC nhánh 403: trước đây nhánh này đọc cfg.lang khi cfg
    // còn ở temporal dead zone -> ReferenceError thay vì trả 403.
    const cfg = load()
    if (!loopback) {
      sendJson(res, 403, { ok: false, error: tf(cfg.lang, 'chỉ cho phép từ localhost') })
      return
    }
    const body = await readBody(req)
    try {
      const out = await dispatch(String(body.op || ''), body)
      // mọi thông báo/log đi ra client đều qua bộ dịch (log Python là tiếng Việt)
      if (out && typeof out.out === 'string') out.out = trLog(cfg.lang, out.out)
      sendJson(res, 200, out)
    } catch (err) {
      log('[workbuddy] api lỗi: ' + (err?.stack || err))
      sendJson(res, 500, { ok: false, error: String(err?.message || err) })
    }
  }

  return { api }
}

/** Đăng ký vào webServer của host (profile desktop/web). */
export function registerUi(ctx, log = () => {}) {
  const h = makeHandlers(log)
  ctx.effect(() => ctx.webServer.register({ kind: 'exact', path: '/workbuddy/api', handler: h.api }))
}
