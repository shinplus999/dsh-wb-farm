/* dsh-workbuddy — browser half (trang WorkBuddy trong Settings của app).
 *
 * Class component (không hooks) để chạy được với bất kỳ bản React nào host cấp.
 *
 * Cập nhật liên tục: 2s đọc nhanh (file, ~3ms) + 20s đọc live từ hub.
 * Mọi thao tác trả về luôn trạng thái mới -> không cần bấm t("Làm mới").
 */
window.__ModuleLoader__.load({
  id: `dsh-workbuddy`,
  factory: require => {
    var module = { exports: {} }
    var exports = module.exports
    Object.defineProperty(exports, Symbol.toStringTag, { value: `Module` })

    const React = require("react")
    const h = React.createElement

    const BORDER = "1px solid rgba(127,127,127,0.26)"
    const HAIR = "1px solid rgba(127,127,127,0.14)"

    const S = {
      root: { display: "block", position: "relative", width: "100%", boxSizing: "border-box", fontSize: 13, padding: "2px 0 6px" },

      head: { display: "flex", alignItems: "center", gap: 8, marginBottom: 12, flexWrap: "wrap" },
      title: { fontSize: 15, fontWeight: 650, margin: 0, lineHeight: "20px", flex: "1 1 auto" },

      row: { display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" },
      grid2: { display: "flex", gap: 10, marginBottom: 10, alignItems: "stretch" },

      card: { border: BORDER, borderRadius: 10, padding: 12, display: "block", boxSizing: "border-box" },
      stat: { border: BORDER, borderRadius: 10, padding: "10px 12px", flex: "1 1 0", minWidth: 0, boxSizing: "border-box" },

      cardHead: { display: "flex", alignItems: "center", gap: 8, marginBottom: 8, flexWrap: "wrap" },
      cardTitle: { fontWeight: 650, fontSize: 13, flex: "1 1 auto", minWidth: 60 },

      muted: { opacity: 0.62, fontSize: 11.5, lineHeight: "15px" },
      big: { fontSize: 22, fontWeight: 650, lineHeight: "26px" },

      table: { width: "100%", borderCollapse: "collapse", tableLayout: "fixed", fontSize: 12.5 },
      th: { textAlign: "left", padding: "6px 8px", opacity: 0.65, fontSize: 11, borderBottom: BORDER, fontWeight: 600 },
      td: { padding: "6px 8px", borderBottom: HAIR, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" },
      tdAction: { padding: "6px 8px", borderBottom: HAIR, whiteSpace: "nowrap", textAlign: "right" },

      input: { width: "100%", boxSizing: "border-box", padding: "5px 8px", borderRadius: 7, border: "1px solid rgba(127,127,127,0.32)", background: "transparent", color: "inherit", font: "inherit", height: 30 },
      btn: { padding: "0 12px", height: 28, borderRadius: 7, border: "none", background: "#2563eb", color: "#fff", font: "inherit", fontWeight: 600, cursor: "pointer", whiteSpace: "nowrap", lineHeight: "26px" },
      ghost: { padding: "0 10px", height: 28, borderRadius: 7, border: "1px solid rgba(127,127,127,0.32)", background: "transparent", color: "inherit", font: "inherit", cursor: "pointer", fontSize: 12, whiteSpace: "nowrap", lineHeight: "26px" },
      small: { padding: "0 9px", height: 25, borderRadius: 6, border: "1px solid rgba(127,127,127,0.32)", background: "transparent", color: "inherit", font: "inherit", cursor: "pointer", fontSize: 11.5, whiteSpace: "nowrap", lineHeight: "23px" },
      smallDanger: { padding: "0 9px", height: 25, borderRadius: 6, border: "1px solid rgba(220,80,80,0.5)", background: "transparent", color: "#e06060", font: "inherit", cursor: "pointer", fontSize: 11.5, whiteSpace: "nowrap", lineHeight: "23px" },

      pre: { background: "rgba(127,127,127,0.1)", borderRadius: 7, padding: 9, maxHeight: 170, overflow: "auto", fontSize: 11.5, whiteSpace: "pre-wrap", margin: 0 },
      label: { display: "block", fontSize: 11.5, opacity: 0.62, margin: "0 0 3px" },
      field: { flex: "1 1 0", minWidth: 130 },
      fieldWide: { flex: "1 1 100%", minWidth: 0 },
      dot: { display: "inline-block", width: 6, height: 6, borderRadius: 3, marginRight: 5, verticalAlign: "middle" },
      badge: { fontSize: 11, padding: "1px 7px", borderRadius: 20, background: "rgba(127,127,127,0.16)", opacity: 0.85 },
    }

    // ---- i18n: en (mặc định) / vi / zh ----
    // Khoá là chính câu tiếng Việt -> không phải đổi key khi thêm chuỗi mới,
    // thiếu bản dịch thì tự rơi về tiếng Việt thay vì hiện "undefined".
    let LANG = "en"

    const DICT = {
      en: {
      "Làm mới": "Refresh",
      "đang tải…": "loading…",
      "đang chạy…": "running…",
      "đang bắt đầu đăng ký…": "starting signup…",
      "đã bắt đầu": "started",
      "đang hỏi upstream…": "asking upstream…",
      "lỗi nhập": "import error",
      "đang tạo link đăng nhập…": "creating login link…",
      "tài khoản mới": "new account",
      "đã thêm: ": "added: ",
      "hết thời gian chờ đăng nhập": "login timed out",
      "lỗi không rõ": "unknown error",
      "Thử lại": "Retry",
      "Cập nhật credit": "Refresh credits",
      "Đang đăng ký…": "Signing up…",
      "Đăng ký acc mới": "New account",
      "Tổng credit": "Total credit",
      "Trạng thái": "Status",
      "dưới ngưỡng": "below threshold",
      "bình thường": "normal",
      "sẽ tự đăng ký acc mới": "will auto sign up",
      "không cần làm gì": "nothing to do",
      "＋ Đăng nhập": "＋ Sign in",
      "Nhập JSON": "Import JSON",
      "Xuất JSON": "Export JSON",
      "Bỏ chọn": "Clear selection",
      "chờ đăng nhập…": "waiting for sign-in…",
      "chưa có tài khoản — bấm Đăng nhập hoặc Nhập JSON": "no accounts yet — use Sign in or Import JSON",
      "Tài khoản": "Accounts",
      "Credit": "Credit",
      "bị WorkBuddy ban": "banned by WorkBuddy",
      "đang hoạt động": "active",
      "đang tắt": "disabled",
      "chạy": "on",
      "tắt": "off",
      "tài khoản bị ban — bật cũng bị hub tắt lại": "account is banned — enabling it gets re-disabled by the hub",
      "Tắt": "Disable",
      "Bật": "Enable",
      "Xoá": "Delete",
      "Cài đặt": "Settings",
      "Mã giới thiệu": "Referral code",
      "Ngưỡng credit": "Credit threshold",
      "API key api999api": "api999api key",
      "Linked app (id/tên)": "Linked app (id/name)",
      "Thêm Gmail vào pool — email|pass|2fa hoặc link fast-login": "Add Gmail to pool — email|pass|2fa or fast-login link",
      "Thêm vào pool": "Add to pool",
      "Mua 1 mail": "Buy 1 mail",
      "Tự động đăng ký khi hết credit": "Auto sign-up when credits run out",
      "Model free trước — hết hạn mức mới sang bản paid": "Free models first — switch to paid only after the free quota is used up",
      "Lưu": "Save",
      "Kiểm tra proxy": "Test proxy",
      "chưa có cấu hình": "not configured",
      "Nhật ký": "Log",
      "không đọc được trạng thái": "cannot read status",
      "Gmail trong pool (": "Gmail in pool (",
      "ngưỡng ": "threshold ",
      "Tài khoản ": "Accounts ",
      "Xoá ": "Delete ",
      " khỏi pool?": " from the pool?",
      "Xoá tài khoản ": "Delete account ",
      "Xuất": "Export",
      "đã xuất": "exported",
      "tài khoản": "account(s)",
      " (đã chọn)": " (selected)",
      " (tất cả)": " (all)",
      },
      vi: {},
      zh: {
      "Làm mới": "刷新",
      "đang tải…": "加载中…",
      "đang chạy…": "运行中…",
      "đang bắt đầu đăng ký…": "正在开始注册…",
      "đã bắt đầu": "已开始",
      "đang hỏi upstream…": "正在询问上游…",
      "lỗi nhập": "导入错误",
      "đang tạo link đăng nhập…": "正在创建登录链接…",
      "tài khoản mới": "新账号",
      "đã thêm: ": "已添加：",
      "hết thời gian chờ đăng nhập": "登录超时",
      "lỗi không rõ": "未知错误",
      "Thử lại": "重试",
      "Cập nhật credit": "刷新额度",
      "Đang đăng ký…": "注册中…",
      "Đăng ký acc mới": "注册新账号",
      "Tổng credit": "总积分",
      "Trạng thái": "状态",
      "dưới ngưỡng": "低于阈值",
      "bình thường": "正常",
      "sẽ tự đăng ký acc mới": "将自动注册",
      "không cần làm gì": "无需操作",
      "＋ Đăng nhập": "＋ 登录",
      "Nhập JSON": "导入 JSON",
      "Xuất JSON": "导出 JSON",
      "Bỏ chọn": "取消选择",
      "chờ đăng nhập…": "等待登录…",
      "chưa có tài khoản — bấm Đăng nhập hoặc Nhập JSON": "暂无账号 — 请登录或导入 JSON",
      "Tài khoản": "账号",
      "Credit": "额度",
      "bị WorkBuddy ban": "被 WorkBuddy 封禁",
      "đang hoạt động": "运行中",
      "đang tắt": "已关闭",
      "chạy": "开",
      "tắt": "关",
      "tài khoản bị ban — bật cũng bị hub tắt lại": "账号已被封禁 — 启用后也会被 hub 关闭",
      "Tắt": "关闭",
      "Bật": "启用",
      "Xoá": "删除",
      "Cài đặt": "设置",
      "Mã giới thiệu": "邀请码",
      "Ngưỡng credit": "额度阈值",
      "API key api999api": "api999api 密钥",
      "Linked app (id/tên)": "Linked app（ID/名称）",
      "Thêm Gmail vào pool — email|pass|2fa hoặc link fast-login": "添加 Gmail 到池 — email|pass|2fa 或 fast-login 链接",
      "Thêm vào pool": "加入池",
      "Mua 1 mail": "购买 1 个邮箱",
      "Tự động đăng ký khi hết credit": "额度用完后自动注册",
      "Model free trước — hết hạn mức mới sang bản paid": "优先使用免费模型 — 免费额度用尽后才切换到付费版本",
      "Lưu": "保存",
      "Kiểm tra proxy": "测试代理",
      "chưa có cấu hình": "未配置",
      "Nhật ký": "日志",
      "không đọc được trạng thái": "无法读取状态",
      "Gmail trong pool (": "池中 Gmail（",
      "ngưỡng ": "阈值 ",
      "Tài khoản ": "账号 ",
      "Xoá ": "删除 ",
      " khỏi pool?": " 从池中移除？",
      "Xoá tài khoản ": "删除账号 ",
      "Xuất": "导出",
      "đã xuất": "已导出",
      "tài khoản": "个账号",
      " (đã chọn)": "（已选）",
      " (tất cả)": "（全部）",
      },
    }

    // Bổ sung: chuỗi phát sinh trong thao tác (xuất/nhập, proxy, pool…).
    const EXTRA = {
      en: {
      "lỗi xuất": "export error",
      "đang đọc ": "reading ",
      "file không phải JSON hợp lệ": "file is not valid JSON",
      "không tạo được link": "cannot create the login link",
      "đã mở trang đăng nhập WorkBuddy.\nĐăng nhập xong quay lại đây — tự nhận khi xong.\n": "Opened the WorkBuddy sign-in page.\nFinish signing in and come back — the account is picked up automatically.\n",
      "đã lưu": "saved",
      "lỗi": "error",
      "đang thêm gmail…": "adding gmail…",
      "pool trống": "pool is empty",
      "Proxy xoay — áp cho toàn bộ traffic upstream (mỗi dòng host:port:user:pass)": "Rotating proxy — applies to all upstream traffic (one host:port:user:pass per line)",
      "Bật proxy cho mọi request của app (chat, credit, đăng ký)": "Enable proxy for every app request (chat, credits, sign-up)",
      "đã nhập": "imported",
      "tài khoản từ": "account(s) from",
      },
      vi: {},
      zh: {
      "lỗi xuất": "导出错误",
      "đang đọc ": "正在读取 ",
      "file không phải JSON hợp lệ": "文件不是有效的 JSON",
      "không tạo được link": "无法创建登录链接",
      "đã mở trang đăng nhập WorkBuddy.\nĐăng nhập xong quay lại đây — tự nhận khi xong.\n": "已打开 WorkBuddy 登录页面。\n完成登录后回到这里 — 会自动接收账号。\n",
      "đã lưu": "已保存",
      "lỗi": "错误",
      "đang thêm gmail…": "正在添加 Gmail…",
      "pool trống": "池为空",
      "Proxy xoay — áp cho toàn bộ traffic upstream (mỗi dòng host:port:user:pass)": "轮换代理 — 适用于所有上游流量（每行 host:port:user:pass）",
      "Bật proxy cho mọi request của app (chat, credit, đăng ký)": "为应用的所有请求启用代理（对话、额度、注册）",
      "đã nhập": "已导入",
      "tài khoản từ": "个账号，来源",
      },
    }

    function t(s) {
      const d = DICT[LANG]
      const e = EXTRA[LANG]
      return (d && d[s]) || (e && e[s]) || s
    }

    function call(op, extra) {
      return fetch("/workbuddy/api", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Object.assign({ op }, extra || {})),
      }).then(r => r.json()).catch(e => ({ ok: false, error: String(e) }))
    }

    // ---- trạng thái sống ngoài component ----
    // Host (settings dialog) có thể render lại và MOUNT LẠI section này liên tục
    // khi agent đang chạy. Nếu state nằm trong component thì mỗi lần mount lại
    // sẽ là st=null -> hiện t("đang tải…") một nhịp -> bảng nháy. Giữ bản cuối ở đây
    // để lần mount sau vẽ ra ngay, và chỉ có đúng một ticker cho cả phiên.
    let LAST_ST = null
    let LAST_FORM = null
    let LAST_LOG = ""
    let LAST_BUSY = ""
    let LAST_SEL = {}
    let INSTANCE = null
    let TICKER = null

    class WorkBuddySection extends React.Component {
      constructor(props) {
        super(props)
        this.state = {
          st: LAST_ST, form: LAST_FORM,
          busy: LAST_BUSY, log: LAST_LOG, err: "", login: null, sel: LAST_SEL, mailInput: "",
        }
        ;["load", "tick", "run", "save", "set", "toggle", "remove", "startLogin",
          "importFile", "exportJson", "toggleSel", "toggleAll", "refreshCredit", "renewNow",
          "removeMail", "startRenewPoll", "syncRenewStatus",
        ].forEach(k => { this[k] = this[k].bind(this) })
      }

      componentDidMount() {
        this._unmounted = false
        INSTANCE = this
        if (LAST_ST) this.load(false, true)   // đã có dữ liệu: làm mới ngầm, không nháy
        else this.load()
        this.syncRenewStatus()
        if (!TICKER) TICKER = setInterval(() => { if (INSTANCE) INSTANCE.tick() }, 3000)
      }

      /** Mount lại không được làm mất nhật ký / lựa chọn đang có. */
      componentDidUpdate() {
        if (this.state.log) LAST_LOG = this.state.log
        LAST_BUSY = this.state.busy === "renew" ? "renew" : ""
        if (this.state.sel && Object.keys(this.state.sel).length) LAST_SEL = this.state.sel
      }

      componentWillUnmount() {
        this._unmounted = true
        if (INSTANCE === this) INSTANCE = null
        if (this._poll) { clearInterval(this._poll); this._poll = null }
        if (this._renewPoll) { clearInterval(this._renewPoll); this._renewPoll = null }
      }

      load(live, keepForm) {
        const silent = !!LAST_ST || keepForm
        if (!silent) this.setState({ busy: "load" })
        call("status", live ? { live: true } : null).then(st => {
          if (!st || typeof st !== "object") return
          const cfg = st.settings
          if (cfg && cfg.lang && cfg.lang !== LANG) {
            LANG = cfg.lang
          }
          const next = {
            st, busy: silent ? this.state.busy : "",
            err: st.ok ? "" : (st.error || t("không đọc được trạng thái")),
          }
          if (cfg && !keepForm) {
            next.form = {
              refCode: cfg.refCode || "",
              minCredits: cfg.minCredits != null ? cfg.minCredits : 10,
              autoRenew: !!cfg.autoRenew,
              fallbackFree: cfg.fallbackFree !== false,
              panelPassword: "",
              mailKey: (cfg.mail && cfg.mail.apiKey) || "",
              mailProduct: (cfg.mail && cfg.mail.product) || "466",
              proxyList: ((cfg.proxy && cfg.proxy.list) || []).join("\n"),
              proxyOn: !!(cfg.proxy && cfg.proxy.enabled),
            }
          }
          this._shape = this.sigShape(st)
          this._nums = this.sigNums(st)
          this._numAt = Date.now()
          LAST_ST = st
          if (next.form) LAST_FORM = next.form
          this.setState(next)
        })
      }

      /** Dấu vân tay dữ liệu: giống nhau thì không setState -> không nháy. */
      /** Dấu vân tay phần CẤU TRÚC: thêm/xoá/bật/tắt/ban/đổi tên. */
      sigShape(st) {
        return (st.accounts || []).map(a => [
          a.uid, a.enabled ? 1 : 0, a.banned ? 1 : 0, a.nickname || "",
        ].join("~")).join("|") + "::" + (st.pool || []).map(m => m.email || "").join(",")
      }

      /** Tổng credit các acc đang bật, không tính acc bị ban. */
      totalOf(st) {
        const accs = (st && st.accounts) || []
        if (accs.length) {
          // Luôn tự cộng từ danh sách account để không phụ thuộc server cũ
          // (server cũ có thể trả total/best đã tính cả acc bị ban).
          return accs
            .filter(a => a.enabled !== false && !a.banned)
            .reduce((sum, a) => sum + (typeof a.remain === 'number' ? a.remain : 0), 0)
        }
        if (st && typeof st.total === 'number') return st.total
        if (st && typeof st.best === 'number') return st.best
        return 0
      }

      /** Dấu vân tay phần SỐ: credit (làm tròn 1 chữ số cho khỏi nhảy vụn). */
      sigNums(st) {
        return (st.accounts || []).map(a =>
          a.remain == null ? "-" : Number(a.remain).toFixed(1)).join("|")
          + "#" + Number(this.totalOf(st)).toFixed(1)
      }

      tick() {
        if (this.state.busy) return
        // vừa bấm bật/tắt/xoá: giữ nguyên UI 4s để hub kịp ghi file
        if (Date.now() < (this._lockUntil || 0)) return
        call("status").then(st => {
          if (!st || !st.ok || !st.accounts) return
          const shape = this.sigShape(st)
          const nums = this.sigNums(st)
          const now = Date.now()

          if (shape !== this._shape) {
            // thêm/xoá/bật/tắt: hiện ngay
            this._shape = shape; this._nums = nums; this._numAt = now
            LAST_ST = st
            this.setState({ st })
            return
          }
          if (nums === this._nums) return
          // chỉ có số credit đổi (app đang chạy request): gộp lại, 10s mới vẽ 1 lần
          if (now - (this._numAt || 0) < 10000) return
          this._nums = nums; this._numAt = now
          LAST_ST = st
          this.setState({ st })
        })
      }

      /**
       * keepLocal: thao tác trên một tài khoản (bật/tắt, xoá) — giữ nguyên trạng
       * thái đã cập nhật lạc quan, KHÔNG ghi đè bằng bản đọc có thể còn cũ
       * (nếu ghi đè, dòng sẽ nhảy về giá trị cũ rồi 3s sau mới đúng = giật).
       */
      applyResult(r, keepLocal) {
        const patch = { busy: "", log: (r && (r.out || r.error)) || "" }
        if (r && r.accounts && !keepLocal) {
          patch.st = r
          this._shape = this.sigShape(r); this._nums = this.sigNums(r); this._numAt = Date.now()
        }
        this.setState(patch)
        if (!keepLocal) this.load(false, true)
      }

      removeMail(email) {
        if (!window.confirm(t("Xoá ") + email + t(" khỏi pool?"))) return
        this.setState({ busy: "mail" })
        call("pool-remove", { email }).then(r => this.applyResult(r))
      }

      run(op, extra) {
        this.setState({ busy: op, log: t("đang chạy…") })
        call(op, extra).then(r => this.applyResult(r))
      }

      startRenewPoll() {
        if (this._renewPoll) clearInterval(this._renewPoll)
        this._renewPoll = setInterval(() => {
          call("renew-log").then(s => {
            if (this._unmounted || !s) return
            this.setState({ log: (s.out || "").slice(-3000) })
            if (!s.running) {
              clearInterval(this._renewPoll); this._renewPoll = null
              LAST_BUSY = ""
              this.setState({ busy: "" })
              this.load(true)
            }
          })
        }, 2000)
      }

      syncRenewStatus() {
        call("renew-log").then(s => {
          if (this._unmounted || !s) return
          if (s.running) {
            LAST_BUSY = "renew"
            this.setState({ busy: "renew", log: (s.out || this.state.log || "").slice(-3000) })
            this.startRenewPoll()
          } else if (this.state.busy === "renew" || LAST_BUSY === "renew") {
            LAST_BUSY = ""
            this.setState({ busy: "", log: (s.out || this.state.log || "").slice(-3000) })
            this.load(true)
          }
        })
      }

      /** Đăng ký acc mới: chạy nền, hỏi tiến độ 2s/lần tới khi xong. */
      renewNow() {
        if (this._renewPoll) clearInterval(this._renewPoll)
        LAST_BUSY = "renew"
        this.setState({ busy: "renew", log: t("đang bắt đầu đăng ký…") })
        call("renew").then(r => {
          if (this._unmounted) return
          this.setState({ log: (r && (r.out || r.error)) || t("đã bắt đầu") })
          this.startRenewPoll()
        })
      }

      refreshCredit() {
        this.setState({ busy: "refresh", log: t("đang hỏi upstream…") })
        call("refresh").then(r => this.applyResult(r))
      }

      toggle(uid, enabled) {
        const st = this.state.st
        this._lockUntil = Date.now() + 4000
        if (st && st.accounts) {
          const accs = st.accounts.map(a => (a.uid === uid ? Object.assign({}, a, { enabled }) : a))
          const next = Object.assign({}, st, { accounts: accs })
          this._shape = this.sigShape(next); this._nums = this.sigNums(next); this._numAt = Date.now()
          this.setState({ st: next, busy: "acc" })
        } else {
          this.setState({ busy: "acc" })
        }
        call("toggle-account", { uid, enabled }).then(r => this.applyResult(r, true))
      }

      remove(uid, nickname) {
        if (!window.confirm(t("Xoá tài khoản ") + nickname + "?")) return
        const st = this.state.st
        this._lockUntil = Date.now() + 4000
        if (st && st.accounts) {
          const accs = st.accounts.filter(a => a.uid !== uid)
          const next = Object.assign({}, st, { accounts: accs })
          this._shape = this.sigShape(next); this._nums = this.sigNums(next); this._numAt = Date.now()
          this.setState({ st: next, busy: "acc" })
        } else {
          this.setState({ busy: "acc" })
        }
        const sel = Object.assign({}, this.state.sel)
        delete sel[uid]
        this.setState({ sel })
        call("remove-account", { uid }).then(r => this.applyResult(r, true))
      }

      toggleSel(uid) {
        const sel = Object.assign({}, this.state.sel)
        if (sel[uid]) delete sel[uid]; else sel[uid] = true
        this.setState({ sel })
      }

      toggleAll() {
        const accs = (this.state.st && this.state.st.accounts) || []
        const allOn = accs.length > 0 && accs.every(a => this.state.sel[a.uid])
        const sel = {}
        if (!allOn) accs.forEach(a => { sel[a.uid] = true })
        this.setState({ sel })
      }

      selectedUids() {
        return Object.keys(this.state.sel).filter(k => this.state.sel[k])
      }

      exportJson() {
        const uids = this.selectedUids()
        this.setState({ busy: "export" })
        call("export", uids.length ? { uids } : null).then(r => {
          if (!r.ok) { this.setState({ busy: "", log: r.error || t("lỗi xuất") }); return }
          try {
            const blob = new Blob([JSON.stringify(r.doc, null, 1)], { type: "application/json" })
            const a = document.createElement("a")
            a.href = URL.createObjectURL(blob)
            a.download = "workbuddy-accounts-" + (uids.length ? uids.length + "acc-" : "") + Date.now() + ".json"
            document.body.appendChild(a); a.click(); a.remove()
            setTimeout(() => URL.revokeObjectURL(a.href), 4000)
          } catch { /* vẫn còn file server */ }
          this.setState({
            busy: "",
            log: `đã xuất ${r.count} tài khoản` + (uids.length ? t(" (đã chọn)") : t(" (tất cả)"))
              + (r.path ? "\nfile: " + r.path : ""),
          })
        })
      }

      importFile(e) {
        const f = e.target.files && e.target.files[0]
        e.target.value = ""
        if (!f) return
        this.setState({ busy: "import", log: t("đang đọc ") + f.name + "…" })
        const fr = new FileReader()
        fr.onload = () => {
          let doc = null
          try { doc = JSON.parse(String(fr.result)) } catch { }
          if (!doc) { this.setState({ busy: "", log: t("file không phải JSON hợp lệ") }); return }
          call("import", { doc }).then(r => {
            const patch = { busy: "", log: r.ok ? (t("đã nhập") + " " + r.imported + " " + t("tài khoản từ") + " " + f.name) : (r.error || t("lỗi nhập")) }
            if (r && r.accounts) patch.st = r
            this.setState(patch)
            this.load(true, true)
          })
        }
        fr.readAsText(f)
      }

      startLogin() {
        this.setState({ busy: "login", log: t("đang tạo link đăng nhập…") })
        call("login-start").then(r => {
          if (!r.ok || !r.url) { this.setState({ busy: "", log: r.error || t("không tạo được link") }); return }
          try { window.open(r.url, "_blank", "noopener") } catch { }
          this.setState({
            busy: "", login: { state: r.state, url: r.url },
            log: "đã mở trang đăng nhập WorkBuddy.\nĐăng nhập xong quay lại đây — tự nhận khi xong.\n" + r.url,
          })
          this.pollLogin(r.state, 0)
        })
      }

      pollLogin(state, tries) {
        if (this._poll) clearInterval(this._poll)
        this._poll = setInterval(() => {
          tries += 1
          call("login-poll", { state }).then(r => {
            if (r.ok && r.done) {
              clearInterval(this._poll); this._poll = null
              const who = (r.account && r.account.nickname) || t("tài khoản mới")
              this.setState({ login: null, log: t("đã thêm: ") + who })
              this.load(true, true)
              return
            }
            if (tries > 100) { clearInterval(this._poll); this._poll = null; this.setState({ login: null, log: t("hết thời gian chờ đăng nhập") }) }
          })
        }, 3000)
      }

      save() {
        const f = this.state.form
        if (!f) return
        const patch = {
          refCode: String(f.refCode || "").trim(),
          minCredits: Number(f.minCredits) || 10,
          autoRenew: !!f.autoRenew,
          fallbackFree: f.fallbackFree !== false,
          mail: { apiKey: String(f.mailKey || "").trim(), product: String(f.mailProduct || "466").trim(), amount: 1 },
          proxy: { enabled: !!f.proxyOn, list: String(f.proxyList || "").split(/\r?\n/).map(s => s.trim()).filter(Boolean) },
        }
        if (f.panelPassword) patch.panelPassword = f.panelPassword
        this.setState({ busy: "save" })
        call("save-settings", { patch }).then(r => {
          this.setState({ busy: "", log: r.ok ? t("đã lưu") : (r.error || t("lỗi")) })
          this.load(true)
        })
      }

      set(k, v) { this.setState({ form: Object.assign({}, this.state.form, { [k]: v }) }) }

      field(key, label, opts) {
        opts = opts || {}
        return h("div", { style: opts.wide ? S.fieldWide : S.field },
          h("label", { style: S.label }, label),
          h("input", {
            style: S.input, type: opts.type || "text",
            value: this.state.form ? this.state.form[key] : "",
            placeholder: opts.placeholder || "",
            onChange: e => this.set(key, e.target.value),
          }))
      }

      render() {
        const { st, busy, log, form, err, login, sel } = this.state

        if (!st) return h("div", { style: S.root }, h("div", { style: S.muted }, t("đang tải…")))

        if (!st.ok) {
          return h("div", { style: S.root },
            h("div", { style: S.card },
              h("div", { style: S.title }, "WorkBuddy"),
              h("div", { style: Object.assign({}, S.muted, { marginTop: 6 }) }, err || t("lỗi không rõ")),
              h("div", { style: { marginTop: 10 } },
                h("button", { style: S.ghost, onClick: () => this.load(true) }, t("Thử lại")))))
        }

        const accs = st.accounts || []
        const total = this.totalOf(st)
        // Ngưỡng luôn tính theo tổng credit của acc đang bật & không bị ban.
        const below = total < Number(st.minCredits || 0)
        const picked = this.selectedUids()
        const allOn = accs.length > 0 && accs.every(a => sel[a.uid])

        return h("div", { style: S.root },

          /* ---------- tiêu đề + hành động chính ---------- */
          h("div", { style: S.head },
            h("div", { style: S.title }, "WorkBuddy"),
            h("select", {
              style: Object.assign({}, S.small, { paddingLeft: 6, paddingRight: 4 }),
              value: LANG,
              title: "Language",
              onChange: e => {
                LANG = e.target.value
                call("save-settings", { patch: { lang: LANG } })
                this.forceUpdate()
              },
            },
              h("option", { value: "en" }, "EN"),
              h("option", { value: "vi" }, "VI"),
              h("option", { value: "zh" }, "中文")),
            h("button", { style: S.ghost, onClick: () => this.load(true), disabled: !!busy }, t("Làm mới")),
            h("button", { style: S.ghost, onClick: this.refreshCredit, disabled: !!busy }, t("Cập nhật credit")),
            h("button", { style: S.btn, onClick: this.renewNow, disabled: !!busy },
              busy === "renew" ? t("Đang đăng ký…") : t("Đăng ký acc mới"))),

          /* ---------- 2 ô số liệu ---------- */
          h("div", { style: S.grid2 },
            h("div", { style: S.stat },
              h("div", { style: S.muted }, t("Tổng credit")),
              h("div", { style: S.big }, Number(total).toFixed(2)),
              h("div", { style: S.muted }, t("ngưỡng ") + st.minCredits)),
            h("div", { style: S.stat },
              h("div", { style: S.muted }, t("Trạng thái")),
              h("div", { style: { fontSize: 14, fontWeight: 650, lineHeight: "26px", color: below ? "#f2b03d" : "#35c07f" } },
                below ? t("dưới ngưỡng") : t("bình thường")),
              h("div", { style: S.muted }, below ? t("sẽ tự đăng ký acc mới") : t("không cần làm gì")))),

          /* ---------- tài khoản (3 nút nằm ngay đây) ---------- */
          h("div", { style: Object.assign({}, S.card, { marginBottom: 10 }) },
            h("div", { style: S.cardHead },
              h("div", { style: S.cardTitle },
                t("Tài khoản "),
                h("span", { style: S.badge }, accs.length)),
              h("button", { style: S.small, onClick: this.startLogin, disabled: !!busy }, t("＋ Đăng nhập")),
              h("label", { style: Object.assign({}, S.small, { display: "inline-block", boxSizing: "border-box" }) },
                t("Nhập JSON"),
                h("input", { type: "file", accept: ".json,application/json", style: { display: "none" }, onChange: this.importFile })),
              h("button", { style: S.small, onClick: this.exportJson, disabled: !!busy },
                picked.length ? (t("Xuất") + " " + picked.length + " acc") : t("Xuất JSON")),
              picked.length ? h("button", { style: S.small, onClick: () => this.setState({ sel: {} }) }, t("Bỏ chọn")) : null,
              login ? h("span", { style: S.muted }, t("chờ đăng nhập…")) : null),

            accs.length === 0
              ? h("div", { style: Object.assign({}, S.muted, { padding: "10px 2px" }) },
                  t("chưa có tài khoản — bấm Đăng nhập hoặc Nhập JSON"))
              : h("table", { style: S.table },
                  h("thead", null, h("tr", null,
                    h("th", { style: Object.assign({}, S.th, { width: "28px", padding: "6px 4px 6px 8px" }) },
                      h("input", { type: "checkbox", checked: allOn, onChange: this.toggleAll })),
                    h("th", { style: Object.assign({}, S.th, { width: "auto" }) }, t("Tài khoản")),
                    h("th", { style: Object.assign({}, S.th, { width: "70px" }) }, t("Credit")),
                    h("th", { style: Object.assign({}, S.th, { width: "62px" }) }, t("Trạng thái")),
                    h("th", { style: Object.assign({}, S.th, { width: "106px", textAlign: "right" }) }, ""))),
                  h("tbody", null, accs.map(a =>
                    h("tr", { key: a.uid },
                      h("td", { style: Object.assign({}, S.td, { padding: "6px 4px 6px 8px" }) },
                        h("input", { type: "checkbox", checked: !!sel[a.uid], onChange: () => this.toggleSel(a.uid) })),
                      h("td", { style: Object.assign({}, S.td, { fontSize: 11.5 }), title: a.nickname }, a.nickname),
                      h("td", { style: S.td }, a.remain == null ? "—" : Number(a.remain).toFixed(1)),
                      h("td", {
                        style: S.td,
                        title: a.banned ? t("bị WorkBuddy ban") : (a.enabled ? t("đang hoạt động") : t("đang tắt")),
                      },
                        h("span", {
                          style: Object.assign({}, S.dot, {
                            background: a.banned ? "#e06060" : (a.enabled ? "#35c07f" : "#8a8a8a"),
                          }),
                        }),
                        h("span", { style: a.banned ? { color: "#e06060" } : null },
                          a.banned ? "ban" : (a.enabled ? t("chạy") : t("tắt")))),
                      h("td", { style: S.tdAction },
                        h("button", {
                          style: S.small,
                          disabled: !!busy || (!!a.banned && !a.enabled),
                          title: a.banned && !a.enabled ? t("tài khoản bị ban — bật cũng bị hub tắt lại") : "",
                          onClick: () => this.toggle(a.uid, !a.enabled),
                        }, a.enabled ? t("Tắt") : t("Bật")),
                        h("span", null, " "),
                        h("button", { style: S.smallDanger, disabled: !!busy, onClick: () => this.remove(a.uid, a.nickname) },
                          t("Xoá")))))))),

          /* ---------- cài đặt ---------- */
          h("div", { style: Object.assign({}, S.card, { marginBottom: 10 }) },
            h("div", { style: S.cardHead }, h("div", { style: S.cardTitle }, t("Cài đặt"))),
            form ? h("div", null,
              h("div", { style: Object.assign({}, S.row, { flexWrap: "nowrap", marginBottom: 8 }) },
                this.field("refCode", t("Mã giới thiệu"), { placeholder: "YOUR_REF_CODE" }),
                this.field("minCredits", t("Ngưỡng credit"), { type: "number" })),
              h("div", { style: Object.assign({}, S.row, { flexWrap: "nowrap", marginBottom: 8 }) },
                this.field("mailKey", t("API key api999api")),
                this.field("mailProduct", t("Linked app (id/tên)"))),
              h("label", { style: S.label }, t("Thêm Gmail vào pool — email|pass|2fa hoặc link fast-login")),
              h("textarea", {
                style: Object.assign({}, S.input, { height: "auto", minHeight: 52, fontFamily: "ui-monospace,Consolas,monospace", fontSize: 11.5, padding: "6px 8px" }),
                placeholder: "user@gmail.com|password|TOTPSECRET\nhttps://api999api.com/fast-login/?uid=...",
                value: this.state.mailInput || "",
                onChange: e => this.setState({ mailInput: e.target.value }),
              }),
              h("div", { style: Object.assign({}, S.row, { marginTop: 8 }) },
                h("button", {
                  style: S.ghost,
                  disabled: !!busy || !(this.state.mailInput || "").trim(),
                  onClick: () => {
                    const text = this.state.mailInput || ""
                    this.setState({ busy: "mail", log: t("đang thêm gmail…") })
                    call("add-mails", { text }).then(r => {
                      this.applyResult(r)
                      if (r && r.ok) this.setState({ mailInput: "" })
                    })
                  },
                }, t("Thêm vào pool")),
                h("button", {
                  style: S.ghost,
                  onClick: () => this.run("buy-mail", { product: (form && form.mailProduct) || "" }),
                  disabled: !!busy,
                }, t("Mua 1 mail"))),

              h("div", { style: Object.assign({}, S.label, { marginTop: 10 }) },
                t("Gmail trong pool (") + ((st.pool || []).length) + ")"),
              (st.pool || []).length === 0
                ? h("div", { style: S.muted }, t("pool trống"))
                : h("div", { style: { display: "flex", flexDirection: "column", gap: 3 } },
                    (st.pool || []).map(m => h("div", {
                      key: m.email,
                      style: { display: "flex", alignItems: "center", gap: 8 },
                    },
                      h("div", {
                        style: { flex: "1 1 auto", minWidth: 0, fontSize: 11.5, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" },
                        title: m.display || m.email,
                      }, m.display || m.email),
                      h("span", { style: Object.assign({}, S.muted, { whiteSpace: "nowrap" }) },
                        (m.hasLink ? "fast-login" : (m.has2fa ? "2fa" : "no 2fa"))
                        + (m.hasCookie ? " · cookie" : "")
                        + (m.hasLink && m.has2fa ? " · 2fa" : "")),
                      h("button", {
                        style: S.smallDanger, disabled: !!busy,
                        onClick: () => this.removeMail(m.email),
                      }, t("Xoá"))))),
              h("div", { style: Object.assign({}, S.row, { marginBottom: 2 }) },
                h("label", { style: Object.assign({}, S.muted, { display: "flex", gap: 6, alignItems: "center", cursor: "pointer" }) },
                  h("input", { type: "checkbox", checked: !!form.autoRenew, onChange: e => this.set("autoRenew", e.target.checked) }),
                  t("Tự động đăng ký khi hết credit"))),
              h("div", { style: Object.assign({}, S.row, { marginBottom: 2 }) },
                h("label", { style: Object.assign({}, S.muted, { display: "flex", gap: 6, alignItems: "center", cursor: "pointer" }) },
                  h("input", { type: "checkbox", checked: form.fallbackFree !== false, onChange: e => this.set("fallbackFree", e.target.checked) }),
                  t("Model free trước — hết hạn mức mới sang bản paid"))),
              h("label", { style: Object.assign({}, S.label, { marginTop: 8 }) },
                t("Proxy xoay — áp cho toàn bộ traffic upstream (mỗi dòng host:port:user:pass)")),
              h("textarea", {
                style: Object.assign({}, S.input, { height: "auto", minHeight: 54, fontFamily: "ui-monospace,Consolas,monospace", fontSize: 11.5, padding: "6px 8px" }),
                value: form.proxyList, onChange: e => this.set("proxyList", e.target.value),
              }),
              h("label", { style: Object.assign({}, S.muted, { display: "flex", gap: 6, alignItems: "center", marginTop: 8, cursor: "pointer" }) },
                h("input", { type: "checkbox", checked: !!form.proxyOn, onChange: e => this.set("proxyOn", e.target.checked) }),
                t("Bật proxy cho mọi request của app (chat, credit, đăng ký)")),
              h("div", { style: Object.assign({}, S.row, { marginTop: 10 }) },
                h("button", { style: S.btn, onClick: this.save, disabled: !!busy }, t("Lưu")),
                h("button", { style: S.ghost, onClick: () => this.run("check-proxy"), disabled: !!busy }, t("Kiểm tra proxy"))))
              : h("div", { style: S.muted }, t("chưa có cấu hình"))),

          /* ---------- nhật ký ---------- */
          log ? h("div", { style: S.card },
            h("div", { style: S.cardHead }, h("div", { style: S.cardTitle }, t("Nhật ký"))),
            h("pre", { style: S.pre }, log)) : null)
      }
    }

    function apply(ctx) {
      ctx.slots.inject(`settings.section`, () => ctx.slots.register({
        name: `settings.section`,
        id: `workbuddy`,
        order: 30,
        label: () => `WorkBuddy`,
      }, WorkBuddySection))
    }

    const inject = [`slots`]
    exports.apply = apply
    exports.inject = inject
    return module.exports
  },
})
