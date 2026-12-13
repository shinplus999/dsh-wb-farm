#!/usr/bin/env node
/**
 * Sinh cordis.patch.yml từ danh sách model thật của hub.
 *   node scripts/gen-patch.mjs [--hub http://127.0.0.1:8788] [--out cordis.patch.yml]
 * Không có hub đang chạy thì dùng models.json đã lưu cạnh script.
 */
import { readFileSync, writeFileSync, existsSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..')
const args = process.argv.slice(2)
const arg = (n, d) => {
  const i = args.indexOf(n)
  return i >= 0 && args[i + 1] ? args[i + 1] : d
}

const HUB = arg('--hub', 'http://127.0.0.1:8788')
const OUT = arg('--out', join(ROOT, 'cordis.patch.yml'))
const CACHE = join(ROOT, 'scripts', 'models.json')
const DEFAULT_MODEL = arg('--default-model', 'deepseek-v4.1-flash')

function apiKey() {
  const p = join(ROOT, 'engine', 'wb', 'accounts', 'settings.json')
  if (!existsSync(p)) return ''
  try {
    const s = JSON.parse(readFileSync(p, 'utf8'))
    return s?.api_keys?.find((k) => k.enabled !== false)?.key || ''
  } catch { return '' }
}

async function fetchModels() {
  const key = apiKey()
  try {
    const res = await fetch(`${HUB}/v1/models`, {
      headers: key ? { Authorization: `Bearer ${key}` } : {},
      signal: AbortSignal.timeout(8000),
    })
    if (res.ok) {
      const d = await res.json()
      if (Array.isArray(d.data) && d.data.length) return d.data
    }
  } catch { /* offline */ }
  if (existsSync(CACHE)) {
    console.warn('[gen-patch] hub không trả lời, dùng cache', CACHE)
    return JSON.parse(readFileSync(CACHE, 'utf8'))
  }
  throw new Error('không lấy được danh sách model và không có cache')
}

const q = (s) => '"' + String(s).replace(/\\/g, '\\\\').replace(/"/g, '\\"') + '"'

function build(models) {
  const out = []
  out.push('# dsh-workbuddy bundle patch — sinh tự động, đừng sửa tay')
  out.push('# Cài plugin = có ngay provider workbuddy + toàn bộ model trong dsh.')
  out.push('')
  out.push('- id: llm-pi-ai')
  out.push('  config:')
  out.push('    providers:')
  out.push('      workbuddy:')
  out.push('        displayName: "WorkBuddy"')
  out.push('        apiKeyEnv: WORKBUDDY_API_KEY')
  out.push('        api: openai-completions')
  out.push(`        baseURL: ${HUB}/v1`)
  out.push('        compat:')
  out.push('          supportsDeveloperRole: false')
  out.push('          maxTokensField: max_tokens')
  out.push('          thinkingFormat: deepseek')
  out.push('        models:')
  for (const m of models) {
    const ctxLen = Number(m.context_length || m.max_input_tokens || 128000)
    const maxOut = Number(m.max_output_tokens || m.max_completion_tokens || 32000)
    const efforts = (m.reasoning_efforts || []).map(String).filter(Boolean)
    out.push(`          - id: ${m.id}`)
    out.push(`            name: ${q(m.name || m.id)}`)
    out.push(`            contextWindow: ${ctxLen}`)
    out.push(`            maxTokens: ${maxOut}`)
    out.push('            input:')
    out.push('              - text')
    if (m.vision) out.push('              - image')
    if (efforts.length) {
      out.push('            reasoningEfforts:')
      for (const e of efforts) out.push(`              ${e}: ${e}`)
    }
  }
  out.push('')
  out.push('- insert:')
  out.push('    - id: dsh-workbuddy')
  out.push("      name: 'dsh-workbuddy'")
  out.push('      inject: [tools, webServer]')
  out.push('      config:')
  out.push('        autoStart: true')
  out.push(`        hubUrl: ${HUB}`)
  out.push('        hubDir: ""')
  out.push('        python: python')
  out.push('        panelPassword: ""')
  out.push('        refCode: ""')
  out.push('        minCredits: 10')
  out.push('        autoRenew: true')
  out.push('        activateWithMax: true')
  out.push('        mail:')
  out.push('          apiKey: ""')
  out.push('          product: "4165"')
  out.push('          amount: 1')
  out.push('          autoBuy: true')
  out.push('        proxy:')
  out.push('          enabled: false')
  out.push('          list: []')
  out.push('')
  out.push('- id: agent-default-model')
  out.push('  config:')
  out.push('    provider: workbuddy')
  out.push(`    model: ${DEFAULT_MODEL}`)
  return out.join('\n') + '\n'
}

const models = await fetchModels()
writeFileSync(join(ROOT, 'scripts', 'models.json'), JSON.stringify(models, null, 1), 'utf8')
writeFileSync(OUT, build(models), 'utf8')
console.log(`[gen-patch] ${models.length} model -> ${OUT}`)
