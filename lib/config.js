/**
 * Cấu hình plugin: một file JSON duy nhất trong $DSH_HOME/workbuddy/config.json
 * Mọi thứ khác (autorenew.json của hub, gmail_pool, proxies.txt) đều sinh ra từ đây.
 */
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

export function dshHome() {
  return process.env.DSH_HOME || join(homedir(), '.dsh')
}

export function stateDir() {
  const dir = join(dshHome(), 'workbuddy')
  mkdirSync(dir, { recursive: true })
  return dir
}

export function configPath() {
  return join(stateDir(), 'config.json')
}

export const DEFAULTS = {
  enabled: true,
  hubUrl: 'http://127.0.0.1:8788',
  hubDir: '',
  python: 'python',
  autoStart: true,
  panelPassword: '',
  refCode: '',
  refMaxUses: 5,
  minCredits: 10,
  autoRenew: true,
  fallbackFree: true,
  lang: 'en',
  mail: { apiKey: '', product: '466', amount: 1, autoBuy: true },
  proxy: { enabled: false, list: [], country: 'VN' },
  accountsFile: 'data/accounts_pool.txt',
}

function merge(base, extra) {
  const out = { ...base }
  for (const [k, v] of Object.entries(extra || {})) {
    if (v && typeof v === 'object' && !Array.isArray(v) && base[k] && typeof base[k] === 'object') {
      out[k] = { ...base[k], ...v }
    } else if (v !== undefined) {
      out[k] = v
    }
  }
  return out
}

export function load() {
  let disk = {}
  try {
    if (existsSync(configPath())) disk = JSON.parse(readFileSync(configPath(), 'utf8'))
  } catch { disk = {} }
  return merge(DEFAULTS, disk)
}

export function save(cfg) {
  writeFileSync(configPath(), JSON.stringify(cfg, null, 2), 'utf8')
  return cfg
}

/** Gộp patch vào config hiện tại rồi ghi. */
export function update(patch) {
  const cfg = merge(load(), patch)
  save(cfg)
  return cfg
}
