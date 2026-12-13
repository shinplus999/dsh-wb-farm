#!/usr/bin/env node
/**
 * Chuẩn bị môi trường cho plugin:
 *   1. tạo API key cho hub (engine/wb/accounts/settings.json) nếu chưa có
 *   2. ghi key vào ~/.dsh/.credentials.yaml  ->  refs.WORKBUDDY_API_KEY
 *   3. kiểm tra python + engine + farmer
 *
 *   node scripts/bootstrap.mjs [--rotate]
 */
import { randomBytes } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..')
const DSH_HOME = process.env.DSH_HOME || join(homedir(), '.dsh')
const rotate = process.argv.includes('--rotate')

const settingsPath = join(ROOT, 'engine', 'wb', 'accounts', 'settings.json')
const credPath = join(DSH_HOME, '.credentials.yaml')

function newKey() {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789'
  const bytes = randomBytes(44)
  let out = ''
  for (const b of bytes) out += alphabet[b % alphabet.length]
  return 'wb-' + out
}

mkdirSync(dirname(settingsPath), { recursive: true })

let settings = null
if (existsSync(settingsPath)) {
  try { settings = JSON.parse(readFileSync(settingsPath, 'utf8')) } catch { settings = null }
}
if (!settings || !Array.isArray(settings.api_keys)) settings = { api_keys: [] }

let existingCredKey = ''
let yaml = existsSync(credPath) ? readFileSync(credPath, 'utf8') : 'version: 1\nrefs:\n'
const credMatch = yaml.match(/^\s*WORKBUDDY_API_KEY:\s*(\S+)\s*$/m)
if (credMatch) existingCredKey = credMatch[1].trim()

let entry = settings.api_keys.find((k) => k.id === 'harness')
const desiredKey = !rotate && existingCredKey ? existingCredKey : (!entry || rotate || !entry.key ? newKey() : entry.key)

if (!entry || entry.key !== desiredKey) {
  if (entry) entry.key = desiredKey
  else {
    entry = {
      id: 'harness',
      name: 'DeepSeek Harness',
      key: desiredKey,
      realm: 'intl',
      models: [],
      accounts: [],
      concurrency_limit: 0,
      daily_token_limit: 0,
      credit_limit: 0,
      enabled: true,
      created_at: new Date().toISOString().slice(0, 16).replace('T', ' '),
      deleted_at: '',
    }
    settings.api_keys.push(entry)
  }
  writeFileSync(settingsPath, JSON.stringify(settings, null, 1), 'utf8')
  console.log('[bootstrap]', existingCredKey && !rotate ? 'đồng bộ API key hiện có:' : 'API key mới:', entry.key.slice(0, 8) + '…')
} else {
  console.log('[bootstrap] dùng lại API key:', entry.key.slice(0, 8) + '…')
}

// --- credentials.yaml -------------------------------------------------------
if (!/^refs:/m.test(yaml)) yaml += '\nrefs:\n'
if (existingCredKey === entry.key) {
  console.log('[bootstrap] giữ nguyên refs.WORKBUDDY_API_KEY trong', credPath)
} else {
  if (/^\s*WORKBUDDY_API_KEY:/m.test(yaml)) {
    yaml = yaml.replace(/^(\s*)WORKBUDDY_API_KEY:.*$/m, `$1WORKBUDDY_API_KEY: ${entry.key}`)
  } else {
    yaml = yaml.replace(/^refs:\s*$/m, `refs:\n  WORKBUDDY_API_KEY: ${entry.key}`)
  }
  writeFileSync(credPath, yaml, 'utf8')
  console.log('[bootstrap] đã ghi refs.WORKBUDDY_API_KEY ->', credPath)
}

// --- kiểm tra engine --------------------------------------------------------
const need = [
  join(ROOT, 'engine', 'wb', 'wb_proxy.py'),
  join(ROOT, 'engine', 'wb', 'wb_autorenew.py'),
  join(ROOT, 'engine', 'farmer', 'src', 'main.py'),
]
for (const p of need) console.log(existsSync(p) ? '  ok   ' + p : '  THIẾU ' + p)

if (!process.argv.includes('--quiet')) {
  console.log('\nXong. Khởi động hub:')
  console.log(`  cd "${join(ROOT, 'engine', 'wb')}" && python -m wb_proxy --host 127.0.0.1 --port 8788`)
  console.log('Cài dependency đăng ký tự động:')
  console.log(`  cd "${join(ROOT, 'engine', 'farmer')}" && pip install -r requirements.txt && python -m playwright install chrome`)
}
