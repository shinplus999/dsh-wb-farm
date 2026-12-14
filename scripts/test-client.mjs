/**
 * Kiểm tra client bundle mà không cần app: giả lập __ModuleLoader__ + require,
 * chạy factory, rồi gọi apply() với ctx.slots giả để xem có đăng ký trang không.
 */
import { readFileSync } from 'node:fs'

const SRC = new URL('../lib/client.js', import.meta.url)

let registered = null
let loaded = null

globalThis.window = {
  __ModuleLoader__: {
    load({ id, factory }) {
      loaded = { id, factory }
    },
  },
}

// react giả: createElement trả về object mô tả cây
const React = {
  Component: class Component {
    constructor(props) { this.props = props; this.state = {} }
    setState(patch) {
      const next = typeof patch === 'function' ? patch(this.state, this.props) : patch
      if (next && typeof next === 'object') Object.assign(this.state, next)
    }
    forceUpdate() {}
  },
  createElement: (type, props, ...children) => ({ type, props, children }),
  useState: (v) => [v, () => {}],
  useEffect: () => {},
  useCallback: (f) => f,
  Fragment: 'Fragment',
}

const requireStub = (name) => {
  if (name === 'react') return React
  if (name === 'react/jsx-runtime') return { jsx: React.createElement, jsxs: React.createElement }
  return {}
}

// chạy bundle
new Function('window', 'require', readFileSync(SRC, 'utf8'))(globalThis.window, requireStub)

let pass = 0
let fail = 0
const ok = (c, m, extra = '') => { if (c) { pass++; console.log('  PASS', m, extra) } else { fail++; console.log('  FAIL', m, extra) } }

console.log('[bundle]')
ok(loaded !== null, 'gọi __ModuleLoader__.load')
ok(loaded?.id === 'dsh-workbuddy', 'id đúng package', String(loaded?.id))

const mod = loaded.factory(requireStub)
console.log('\n[exports]')
ok(typeof mod.apply === 'function', 'có apply')
ok(Array.isArray(mod.inject), 'có inject', JSON.stringify(mod.inject))
ok(mod.inject.includes('slots'), 'inject có slots')

// ctx giả
const ctx = {
  slots: {
    inject(name, fn) { console.log('    inject slot:', name); fn() },
    register(opts, component) { registered = { opts, component } },
  },
  logger: { info: (m) => console.log('    log:', m) },
}
mod.apply(ctx)

console.log('\n[registration]')
ok(registered !== null, 'có register')
ok(registered?.opts?.name === 'settings.section', 'slot settings.section', String(registered?.opts?.name))
ok(registered?.opts?.id === 'workbuddy', 'id workbuddy')
ok(typeof registered?.opts?.label === 'function', 'label là hàm')
if (typeof registered?.opts?.label === 'function') {
  ok(registered.opts.label() === 'WorkBuddy', 'label trả "WorkBuddy"', registered.opts.label())
}
ok(typeof registered?.component === 'function', 'có component')

console.log(`\n${pass} pass, ${fail} fail`)
process.exitCode = fail ? 1 : 0
