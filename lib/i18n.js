/**
 * i18n phía host — cùng khoá với client (khoá là câu tiếng Việt).
 * Ngôn ngữ lấy từ cfg.lang: 'en' (mặc định) | 'vi' | 'zh'.
 */
const HOST_DICT = {
  en: {
      "đang cập nhật credit từ upstream… (số liệu tự hiện khi xong)": "updating credits from upstream… (numbers appear when done)",
      "renew thất bại": "renew failed",
      "đã xoá {0} khỏi pool": "removed {0} from the pool",
      "đã thêm {0} gmail vào pool": "added {0} gmail(s) to the pool",
      " (bỏ {0} dòng trùng/không hợp lệ)": " (skipped {0} duplicate/invalid line(s))",
      "đã cập nhật hạ cấp free → paid": "free → paid fallback updated",
      "lỗi: {0}": "error: {0}",
      "đã lưu {0} proxy · {1} slot trên hub · gắn {2} tài khoản": "saved {0} prox(ies) · {1} slot(s) on the hub · bound {2} account(s)",
      "đã bật": "enabled",
      "đã tắt": "disabled",
      "đã xoá": "deleted",
      "đã nhập {0} tài khoản": "imported {0} account(s)",
      "op không hỗ trợ: {0}": "unsupported op: {0}",
      "không đọc được danh sách tài khoản: {0}": "cannot read the account list: {0}",
      "không có dòng hợp lệ (email|password|2FA)": "no valid line (email|password|2FA)",
      "thiếu email": "missing email",
      "chưa có file pool": "pool file does not exist yet",
      "không có farmer dir": "farmer directory not found",
      "không có engine dir": "engine directory not found",
      "chưa cấu hình mail.apiKey": "mail.apiKey is not configured",
      "thiếu thư viện farmer: {0}": "missing farmer dependencies: {0}",
      "đang đăng ký (chạy nền)…": "signing up (background)…",
      "đã bắt đầu đăng ký (chạy nền)…": "sign-up started (background)…",
      "thiếu uid": "missing uid",
      "file không có danh sách account (cần mảng hoặc {accounts:[...]})": "file has no account list (expects an array or {accounts:[...]})",
      "chỉ cho phép từ localhost": "only allowed from localhost",
  },
  vi: {},
  zh: {
      "đang cập nhật credit từ upstream… (số liệu tự hiện khi xong)": "正在从上游更新额度…（完成后自动显示）",
      "renew thất bại": "续期失败",
      "đã xoá {0} khỏi pool": "已从池中移除 {0}",
      "đã thêm {0} gmail vào pool": "已向池中添加 {0} 个 Gmail",
      " (bỏ {0} dòng trùng/không hợp lệ)": "（跳过 {0} 行重复/无效）",
      "đã cập nhật hạ cấp free → paid": "已更新免费 → 付费降级",
      "lỗi: {0}": "错误：{0}",
      "đã lưu {0} proxy · {1} slot trên hub · gắn {2} tài khoản": "已保存 {0} 个代理 · hub 上 {1} 个槽位 · 绑定 {2} 个账号",
      "đã bật": "已启用",
      "đã tắt": "已关闭",
      "đã xoá": "已删除",
      "đã nhập {0} tài khoản": "已导入 {0} 个账号",
      "op không hỗ trợ: {0}": "不支持的操作：{0}",
      "không đọc được danh sách tài khoản: {0}": "无法读取账号列表：{0}",
      "không có dòng hợp lệ (email|password|2FA)": "没有有效行（email|password|2FA）",
      "thiếu email": "缺少邮箱",
      "chưa có file pool": "池文件尚不存在",
      "không có farmer dir": "找不到 farmer 目录",
      "không có engine dir": "找不到引擎目录",
      "chưa cấu hình mail.apiKey": "未配置 mail.apiKey",
      "thiếu thư viện farmer: {0}": "缺少 farmer 依赖：{0}",
      "đang đăng ký (chạy nền)…": "正在注册（后台）…",
      "đã bắt đầu đăng ký (chạy nền)…": "已开始注册（后台）…",
      "thiếu uid": "缺少 uid",
      "file không có danh sách account (cần mảng hoặc {accounts:[...]})": "文件中没有账号列表（需要数组或 {accounts:[...]}）",
      "chỉ cho phép từ localhost": "仅允许来自 localhost",
  },
}

export function tr(lang, s) {
  const d = HOST_DICT[lang] || HOST_DICT.en
  return (d && d[s]) || s
}

/** Dịch chuỗi có tham số: tf(lang, 'đã xoá {0} khỏi pool', [email]) */
export function tf(lang, s, args) {
  let out = tr(lang, s)
  ;(args || []).forEach((a, i) => {
    out = out.split('{' + i + '}').join(String(a == null ? '' : a))
  })
  return out
}

// ---- dịch log của renew/farmer (chuỗi tiếng Việt do Python in ra) ----
const LOG_MAP = [
  ["\\[renew\\] bước 1: ref signup \\+ chat Max \\.\\.\\.", "step 1: ref signup + Max chat ...", "第 1 步：ref 注册 + Max 对话 ..."],
  ["\\[renew\\] pool gmail cạn, thuê thêm qua api999api \\(gmail_v3\\)\\.\\.\\.", "gmail pool empty, renting more via api999api (gmail_v3)...", "Gmail 池已空，正在通过 api999api (gmail_v3) 租用..."],
  ["\\[renew\\] quá thời gian, đã dừng farmer", "timed out, farmer stopped", "超时，已停止 farmer"],
  ["\\[renew\\] đang tắt \\(autorenew\\.json: enabled=false\\)", "disabled (autorenew.json: enabled=false)", "已关闭（autorenew.json: enabled=false）"],
  ["\\[renew\\] còn tiền, không cần đăng ký", "credits remain, no sign-up needed", "额度充足，无需注册"],
  ["\\[renew\\] dùng gmail: (.+)", "using gmail: $1", "使用 Gmail：$1"],
  ["\\[renew\\] dùng fast-login link: (.+)", "using fast-login link: $1", "使用 fast-login 链接：$1"],
  ["\\[renew\\] credit live từ hub: ([\\d.]+)", "live credit from hub: $1", "hub 实时额度：$1"],
  ["\\[renew\\] hub báo vẫn còn tiền, huỷ renew", "hub reports credits remain, renew cancelled", "hub 报告额度充足，已取消续期"],
  ["\\[renew\\] đã bỏ (\\S+) khỏi pool \\(không dùng lại\\)", "removed $1 from the pool (not reused)", "已从池中移除 $1（不再复用）"],
  ["\\[renew\\] dừng: không tạo/active được account qua ref", "stopped: could not create/activate the account via ref", "已停止：无法通过 ref 创建/激活账号"],
  ["\\[renew\\] hub đã nhận account:", "hub accepted the account:", "hub 已接收账号："],
  ["\\[renew\\] hết thời gian chờ hub nhận account", "timed out waiting for the hub to accept the account", "等待 hub 接收账号超时"],
  ["\\[renew\\] ref signup OK:", "ref signup OK:", "ref 注册成功："],
  ["\\[renew\\] XONG", "DONE", "完成"],
  ["\\[renew\\] chạy:", "running:", "正在执行："],
  ["\\[renew\\] nạp cookie Google cho (.+)", "loading Google cookie for $1", "正在为 $1 载入 Google cookie"],
  ["\\[renew\\] cookie KHÔNG đủ bộ OAuth.*", "cookie is missing the OAuth set (sellers usually return fast-login cookies)", "cookie 缺少 OAuth 集合（卖家通常只给 fast-login cookie）"],
  ["\\[renew\\] cookie trong pool không phải JSON hợp lệ -> bỏ qua", "cookie in the pool is not valid JSON -> skipped", "池中的 cookie 不是有效 JSON -> 已跳过"],
  ["\\[renew\\] thiếu mật khẩu panel.*", "missing panel password", "缺少面板密码"],
  ["\\[renew\\] login/start lỗi (\\d+):", "login/start error $1:", "login/start 错误 $1："],
  ["\\[renew\\] hub không trả authUrl đăng nhập", "hub did not return a login authUrl", "hub 未返回登录 authUrl"],
  ["\\[renew\\] --dry: dừng trước khi gọi hub", "--dry: stop before calling the hub", "--dry：调用 hub 前停止"],
  ["\\[proxy\\] (\\d+)/(\\d+) sống, đúng country", "[proxy] $1/$2 alive, correct country", "[proxy] $1/$2 存活，地区正确"],
  ["\\[run\\] (\\d+)/(\\d+) account cần chạy", "[run] $1/$2 account(s) to run", "[run] 需运行 $1/$2 个账号"],
  ["ref: ref gắn OK", "ref: referral attached OK", "ref：邀请已绑定"],
  ["\\[wb\\] mở ref link:", "[wb] opening ref link:", "[wb] 打开 ref 链接："],
  ["\\[google\\] chooser -> chọn (.+)", "[google] chooser -> selecting $1", "[google] 选择器 -> 选择 $1"],
  ["\\[google\\] nhập email (.+)", "[google] entering email $1", "[google] 输入邮箱 $1"],
  ["\\[google\\] nhập password", "[google] entering password", "[google] 输入密码"],
  ["\\[google\\] nhập TOTP (\\d+)", "[google] entering TOTP $1", "[google] 输入 TOTP $1"],
  ["\\[google\\] rời accounts\\.google\\.com -> hoàn tất", "[google] left accounts.google.com -> done", "[google] 离开 accounts.google.com -> 完成"],
  ["\\[chat\\] model: (\\S+) -> (\\S+) \\(click '(.+)'\\)", "[chat] model: $1 -> $2 (click '$3')", "[chat] 模型：$1 -> $2（点击 '$3'）"],
  ["\\[chat\\] đã gửi:", "[chat] sent:", "[chat] 已发送："],
  ["=> OK_ACTIVATED \\| đã chat 1 câu \\(model=Max\\)", "=> OK_ACTIVATED | sent one message (model=Max)", "=> OK_ACTIVATED | 已发送一条消息（model=Max）"],
  ["\\[done\\] (\\d+)/(\\d+) thành công", "[done] $1/$2 succeeded", "[done] 成功 $1/$2"],
  ["=== KẾT QUẢ ===", "=== RESULT ===", "=== 结果 ==="],
  ["Google yêu cầu xác minh: xác minh -> cần totp_secret hoặc warm profile", "Google requires verification -> needs totp_secret or a warm profile", "Google 要求验证 -> 需要 totp_secret 或已预热的配置文件"],
  ["\\[login-url\\] xong:", "[login-url] done:", "[login-url] 完成："],
  ["\\[login-url\\] đã xoá cookie phiên cũ trước khi login", "[login-url] cleared the previous session cookies", "[login-url] 已清除旧会话 cookie"],
  ["\\[login-url\\] bấm Sign up with Google", "[login-url] clicking Sign up with Google", "[login-url] 点击 Sign up with Google"],
  ["\\[login-url\\] đăng nhập Google", "[login-url] signing in to Google", "[login-url] 登录 Google"],
  ["\\[login-url\\] thử lại với frame mới", "[login-url] retrying with a fresh frame", "[login-url] 使用新 frame 重试"],
  ["\\[login-url\\] không bấm được nút Google", "[login-url] could not click the Google button", "[login-url] 无法点击 Google 按钮"],
  ["\\[wb\\] mở https://www\\.workbuddy\\.ai/app lỗi", "[wb] opening https://www.workbuddy.ai/app failed", "[wb] 打开 https://www.workbuddy.ai/app 失败"],
  ["\\[wb\\] xoá (\\d+) cookie phiên Keycloak cũ", "[wb] cleared $1 old Keycloak session cookie(s)", "[wb] 已清除 $1 个旧 Keycloak 会话 cookie"],
  ["\\[wb\\] không bấm được nút Google trong Keycloak", "[wb] could not click the Google button in Keycloak", "[wb] 无法在 Keycloak 中点击 Google 按钮"],
  ["\\[mailbuy\\] BỎ (\\d+) acc không có 2FA.*", "[mailbuy] skipped $1 account(s) without 2FA (Google blocks them)", "[mailbuy] 已跳过 $1 个无 2FA 的账号（会被 Google 拦截）"],
  ["\\[deps\\] thiếu thư viện farmer -> cài vào Python nhúng.*", "[deps] farmer libraries missing -> installing into the bundled Python (first run, needs network)", "[deps] 缺少 farmer 依赖 -> 安装到内置 Python（首次需要网络）"],
  ["\\[deps\\] đã cài xong thư viện farmer", "[deps] farmer libraries installed", "[deps] farmer 依赖已安装"],
]

/** Dịch từng dòng log; không khớp mẫu nào thì giữ nguyên. */
export function trLog(lang, text) {
  if (!text || lang === 'vi') return text || ''
  const idx = lang === 'zh' ? 2 : 1
  return String(text).split('\n').map((line) => {
    let out = line
    for (const row of LOG_MAP) {
      const re = new RegExp(row[0], 'g')
      if (re.test(out)) {
        out = out.replace(new RegExp(row[0], 'g'), row[idx] || row[1])
      }
    }
    return out
  }).join('\n')
}
