# 更新日志

## v1.1.1 — 2026-12-11

修复 Windows 11 24H2 / 25H2 上动态壁纸“挂载成功但只显示第一帧或不显示”的问题。

### 修复

- **25H2 动态壁纸只显示第一帧**：25H2 桌面由 DirectComposition 合成，Qt 的 backing store 在窗口创建后不再被合成。改为保留 QVideoSink 解码，每帧用 GDI `StretchDIBits` 直接写入分层窗口 DC，并调用 `SetLayeredWindowAttributes` 让 DWM 正常合成。
- **重复发送 0x052C 导致窗口被销毁**：仅在 WorkerW 缺失时发送，已有 WorkerW 时直接复用，避免 Explorer 重建桌面层级、连带销毁已挂载的视频窗口。
- **高 DPI 下画面只铺左上角**：GDI 绘制改用物理客户区尺寸计算 cover，125% / 150% 缩放下也能边到边铺满。
- **冻结画面回滚**：播放器持续 5 秒没有输出新帧时自动停止并回滚，避免桌面留下一张冻住的画面。
- **退出噪音**：停止播放时释放媒体源，减少 `RPC_E_CALL_CANCELED` 日志。

### 发布文件

- `Paperly_v1.1.1_portable.exe`（Windows 10 / 11 单文件便携版）
- 体积与 SHA256 以本次 GitHub Release 附件说明为准。

## v1.1.0 — 2026-12-07

自定义壁纸源正式落地：不用写代码，就能把 JSON API、普通 HTML 网页，以及需要登录 / JavaScript 渲染的壁纸站接进朝暮。

### 新增

- **API（JSON 接口）源**
  - 支持列表路径、字段映射、筛选条件、每次数量、Referer 与额外请求头。
  - 图片 / 标题字段支持 `urls.small`、`author.name` 这种取值，也支持 `https://picsum.photos/id/{id}/1920/1080`、`{width}x{height}` 模板拼接。
  - API Key 支持 URL 查询参数或请求头，落盘前用 Windows DPAPI 加密；只有当前 Windows 用户能解密。
  - 内置 Lorem Picsum（免 Key）、Pixabay 关键词、NASA APOD（需免费 Key）三个模板。
- **网页（普通 HTML）源**
  - 用 BeautifulSoup + soupsieve 解析列表，支持 `src`、`data-src`、`srcset`、背景图 `url(...)` 和相对地址。
  - 粘贴列表地址后点「自动识别」，自动填写列表项、标题、缩略图、作者、详情、原图、分辨率、图片属性等选择器。
- **网页（需要登录 / JavaScript）源**
  - 内置 QtWebEngine 登录浏览器，使用持久化 Profile，登录一次可长期复用。
  - 登录或翻到目标页后点「读取当前页面」，读取渲染后的 HTML 并自动识别。
  - 登录 Cookie 保存在 `%LOCALAPPDATA%\Paperly\web_profile`，预览缩略图、主窗口加载和下载都会带上登录态。
  - 保存的列表地址会自动跟随浏览器最终 URL，避免下次仍去渲染登录前页面。
- **自动识别与真实预览**
  - 识别后直接显示前 6 张真实缩略图，不再只列标题。
  - 预览区支持横向滚动；预览为空时自动隐藏，减少表单占用。
- **少步骤引导**
  - 编辑器顶部按类型显示 1→2→3→4 步：API「粘贴地址 → 填原图字段 → 测试 → 保存」；HTML「粘贴地址 → 自动识别 → 看预览 → 保存」；登录网页「打开网页登录 → 读取当前页面 → 自动识别预览 → 保存」。

### 修复与优化

- 登录网页自动识别后预览缩略图空白：读取页面时同步记录 `document.cookie`，预览请求自动带 Cookie。
- HTML / 登录网页默认收起 API Key 行；地址没有协议自动补 `https://`；长 URL 默认光标回到行首。
- 解析失败提示点「自动识别」；HTTP 403 先建议填 Referer，仍有 403 引导改用登录网页源。
- 识别 / 测试线程未完成时关闭对话框会请求中断并保留引用到线程结束，回调增加关闭守卫，避免关闭时崩溃。
- 地址改变时提示重新识别 / 重新读取，避免拿旧页面配新地址。
- 网页源目前只取首屏，不参与「加载更多」；HttpOnly 且只存在持久 Cookie 库中的票据仍可能拿不到。

### 验证

- API、普通 HTML、登录网页三条路径都在真实 `MainWindow` / `CustomSourceDialog` / `WebSourceBrowser` 控件中走通「填写 → 测试 / 识别 → 预览 → 保存 → 主窗口加载」。
- API 实测 3 张，标题 `API 山间 / API 海边 / API 城市`。
- HTML 实测 3 张，自动识别 `article.wall-item` + `h2.title`，标题 `HTML 暮色 / HTML 花海 / HTML 湖光`。
- 登录网页实测 2 张，真实登录后自动识别 `div.card` + `h2.title`，标题 `登录收藏一 / 登录收藏二`。
- 自动识别、API 预览、Web 预览 Cookie、HTML/Web 后端与集成回归全部通过。

### 发布文件

- `Paperly_v1.1.0_portable.exe`（Windows 10 / 11 单文件便携版）
- 体积与 SHA256 以本次 GitHub Release 附件说明为准。

## v1.0.0 — 2026-12-05

首个正式版：本地壁纸库、静态与动态壁纸、自动轮换、在线壁纸源、多显示器、托盘驻留、标签与收藏。
