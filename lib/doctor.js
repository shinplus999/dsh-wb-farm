/**
 * Tự chẩn đoán: từng lớp cài đặt có sẵn sàng không, kèm bằng chứng.
 * Không sửa gì — chỉ đọc.
 */
import { existsSync } from 'node:fs'
import { join } from 'node:path'
import {
  apiKeyOf, engineDir, farmerDir, isUp, mcpBalance, getJson, runPython,
} from './engine.js'

const mark = (ok) => (ok ? 'ok  ' : 'THIẾU')

export async function doctor(cfg) {
  const rows = []
  const push = (name, ok, detail = '') => rows.push({ name, ok, detail })

  const engine = engineDir(cfg)
  push('engine wb_proxy.py', !!engine && existsSync(join(engine, 'wb_proxy.py')), engine || '(không thấy)')
  push('engine wb_autorenew.py', !!engine && existsSync(join(engine, 'wb_autorenew.py')), '')
  const farmer = farmerDir(cfg)
  push('farmer src/main.py', !!farmer && existsSync(join(farmer, 'src', 'main.py')), farmer || '(không thấy)')

  const key = await apiKeyOf(cfg)
  push('WORKBUDDY_API_KEY', !!key, key ? key.slice(0, 8) + '…' : 'chưa có trong env / credentials.yaml / engine settings')

  const up = await isUp(cfg)
  push('hub đang chạy', up, cfg.hubUrl)

  if (up) {
    const models = await getJson(`${cfg.hubUrl}/v1/models`, {
      headers: key ? { Authorization: `Bearer ${key}` } : {},
    })
    const n = models.json?.data?.length || 0
    push('hub trả /v1/models', models.ok && n > 0, `${n} model${models.ok ? '' : ' — ' + models.text.slice(0, 80)}`)

    const bal = await mcpBalance(cfg)
    push('đọc credit qua MCP', bal.ok, bal.ok ? `${bal.balance} credit, ${bal.accountsEnabled} acc bật` : bal.error)
  }

  push('mật khẩu panel', !!cfg.panelPassword, cfg.panelPassword ? 'đã đặt' : 'trống → không tắt/bật/xoá acc được, không liệt kê chi tiết')
  push('mã giới thiệu', !!cfg.refCode, cfg.refCode || 'trống → acc mới không gắn ref')
  push('API api999api (gmail_v3)', !!cfg.mail?.apiKey, cfg.mail?.apiKey ? 'đã có (linked app ' + (cfg.mail.product || '466') + ')' : 'trống → không tự mua mail')
  push('proxy xoay', !!cfg.proxy?.enabled, `${(cfg.proxy?.list || []).length} proxy, ${cfg.proxy?.enabled ? 'bật' : 'tắt'}`)

  if (engine) {
    const py = await runPython(cfg, ['--version'], { cwd: engine, timeoutMs: 15000 })
    push('python', py.code === 0, (py.out || '').trim().split('\n')[0] || 'không chạy được')
  }
  if (farmer) {
    const mod = await runPython(cfg, ['-c', 'import patchright, playwright; print("patchright ok")'],
      { cwd: farmer, timeoutMs: 30000 })
    push('patchright/playwright', mod.code === 0, (mod.out || '').trim().split('\n').slice(-1)[0])
  }

  const okCount = rows.filter((r) => r.ok).length
  const text = rows.map((r) => `${mark(r.ok)} ${r.name}${r.detail ? ' — ' + r.detail : ''}`).join('\n')
  return { rows, okCount, total: rows.length, text: `${okCount}/${rows.length} mục sẵn sàng\n\n${text}` }
}
