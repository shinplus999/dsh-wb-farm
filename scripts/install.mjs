#!/usr/bin/env node
/**
 * Cài plugin vào một dsh profile.
 *   node scripts/install.mjs [--profile t3-harness] [--copy]
 *
 * Mặc định dùng link: (như dsh-purge) để sửa code là ăn ngay.
 * --copy thì chép vào node_modules của profile (để chia sẻ/gói).
 */
import { cpSync, existsSync, mkdirSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = resolve(join(dirname(fileURLToPath(import.meta.url)), '..'))
const DSH_HOME = process.env.DSH_HOME || join(homedir(), '.dsh')
const args = process.argv.slice(2)
const argOf = (n, d) => {
  const i = args.indexOf(n)
  return i >= 0 && args[i + 1] ? args[i + 1] : d
}
const PROFILE = argOf('--profile', 't3-harness')
const COPY = args.includes('--copy')
const PROFILE_DIR = join(DSH_HOME, 'profiles', PROFILE)
const PKG_NAME = 'dsh-workbuddy'

if (!existsSync(PROFILE_DIR)) {
  console.error('không thấy profile:', PROFILE_DIR)
  process.exit(1)
}

const nmDir = join(PROFILE_DIR, 'node_modules', PKG_NAME)
mkdirSync(dirname(nmDir), { recursive: true })
// PHẢI có entry trong node_modules, nếu không dsh không resolve được bundle và chết lúc khởi động.
if (COPY) {
  rmSync(nmDir, { recursive: true, force: true })
  cpSync(ROOT, nmDir, {
    recursive: true,
    filter: (src) => !/[\\/](node_modules|\.git|__pycache__|profiles)[\\/]/.test(src),
  })
  console.log('[install] đã chép ->', nmDir)
} else {
  let done = false
  try {
    rmSync(nmDir, { recursive: true, force: true })
    // junction: không cần quyền admin trên Windows, vẫn là thư mục thật khi resolve
    symlinkSync(ROOT, nmDir, 'junction')
    done = true
    console.log('[install] junction ->', nmDir)
  } catch (err) {
    console.log('[install] junction lỗi (' + err.message + '), chuyển sang copy')
  }
  if (!done) {
    cpSync(ROOT, nmDir, {
      recursive: true,
      filter: (src) => !/[\\/](node_modules|\.git|__pycache__|profiles)[\\/]/.test(src),
    })
    console.log('[install] đã chép ->', nmDir)
  }
}

// kiểm chứng: node phải resolve được gói từ thư mục profile
try {
  const { execFileSync } = await import('node:child_process')
  const out = execFileSync(process.execPath,
    ['-e', `import('${PKG_NAME}').then(m=>console.log('resolved', m.name||'?')).catch(e=>{console.error(e.message);process.exit(1)})`],
    { cwd: PROFILE_DIR, encoding: 'utf8', timeout: 60000 })
  console.log('[install] kiểm chứng import:', out.trim())
} catch (err) {
  console.error('[install] CẢNH BÁO: không import được gói từ profile:', String(err.stderr || err.message).slice(0, 300))
  console.error('[install] đã dừng trước khi sửa package.json để dsh không bị hỏng.')
  process.exit(2)
}

const pkgPath = join(PROFILE_DIR, 'package.json')
const pkg = JSON.parse(readFileSync(pkgPath, 'utf8'))
pkg.dependencies = pkg.dependencies || {}
pkg.dependencies[PKG_NAME] = COPY
  ? `file:${nmDir.replace(/\\/g, '/')}`
  : `link:${ROOT.replace(/\\/g, '/')}`
pkg.dsh = pkg.dsh || {}
pkg.dsh.profile = pkg.dsh.profile || {}
const bundles = new Set(pkg.dsh.profile.bundles || [])
bundles.add(PKG_NAME)
pkg.dsh.profile.bundles = [...bundles]
writeFileSync(pkgPath, JSON.stringify(pkg, null, 2) + '\n', 'utf8')
console.log('[install] cập nhật', pkgPath)
console.log('          bundles:', pkg.dsh.profile.bundles.join(', '))

// credentials: đảm bảo có key, KHÔNG ghi đè key đang có
const credPath = join(DSH_HOME, '.credentials.yaml')
let yaml = existsSync(credPath) ? readFileSync(credPath, 'utf8') : 'version: 1\nrefs:\n'
const hasKey = /^\s*WORKBUDDY_API_KEY:\s*\S+/m.test(yaml)
console.log(hasKey
  ? '[install] WORKBUDDY_API_KEY đã có trong credentials.yaml — giữ nguyên'
  : '[install] THIẾU WORKBUDDY_API_KEY — chạy: node scripts/bootstrap.mjs')

console.log('\nXong. Khởi động lại dsh để nạp plugin, sau đó mở: http://127.0.0.1:<port>/workbuddy')
