#!/usr/bin/env node
/**
 * Gỡ plugin khỏi profile (khôi phục package.json).
 *   node scripts/uninstall.mjs [--profile t3-harness]
 */
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { join } from 'node:path'

const DSH_HOME = process.env.DSH_HOME || join(homedir(), '.dsh')
const args = process.argv.slice(2)
const i = args.indexOf('--profile')
const PROFILE = i >= 0 && args[i + 1] ? args[i + 1] : 't3-harness'
const pkgPath = join(DSH_HOME, 'profiles', PROFILE, 'package.json')

if (!existsSync(pkgPath)) {
  console.error('không thấy', pkgPath)
  process.exit(1)
}
const pkg = JSON.parse(readFileSync(pkgPath, 'utf8'))
if (pkg.dependencies) delete pkg.dependencies['dsh-workbuddy']
if (pkg.dsh?.profile?.bundles) {
  pkg.dsh.profile.bundles = pkg.dsh.profile.bundles.filter((b) => b !== 'dsh-workbuddy')
}
writeFileSync(pkgPath, JSON.stringify(pkg, null, 2) + '\n', 'utf8')
console.log('[uninstall] đã gỡ khỏi', pkgPath)
console.log('           bundles:', (pkg.dsh?.profile?.bundles || []).join(', '))
console.log('           khởi động lại dsh để áp dụng')
