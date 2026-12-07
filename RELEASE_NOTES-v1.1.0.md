# 朝暮 Paperly v1.1.0

这一版把「自定义壁纸源」做完整：不用写代码，就能接入 JSON API、普通 HTML 网页，以及需要登录 / JavaScript 渲染的壁纸站。

## 新增

- **API / JSON 源**：列表路径、字段映射、筛选、每次数量、Referer、额外请求头；支持 `urls.small` 这类取值和 `{id}` / `{width}x{height}` 模板；API Key 用 Windows DPAPI 加密保存。内置 Lorem Picsum、Pixabay、NASA APOD 模板。
- **普通 HTML 源**：BeautifulSoup + soupsieve 解析，支持 `src`、`data-src`、`srcset`、背景图和相对地址；粘贴地址后点「自动识别」，自动填写列表项、标题、缩略图等选择器。
- **登录 / JavaScript 网页源**：内置 QtWebEngine 登录浏览器，登录一次可长期复用；读取渲染后的页面并自动识别，保存的地址会跟随登录后的最终 URL。
- **真实缩略图预览**：测试 / 自动识别后直接显示前 6 张真实缩略图；登录网页预览、主窗口加载和下载都会带上登录 Cookie。
- **分步引导**：按 API / HTML / 登录网页分别显示 1→2→3→4 步，减少第一次配置的试错。

## 修复

- 修复登录网页自动识别后预览缩略图空白：读取页面时同步记录 `document.cookie`，预览请求自动带 Cookie。
- HTML / 登录网页收起无关的 API Key 行；地址缺协议自动补 `https://`；长 URL 光标回到行首。
- 解析失败提示「自动识别」；403 提示先试 Referer，仍有 403 引导改用登录网页源。
- 关闭正在识别 / 测试的对话框会中断线程并保留引用，避免关闭竞态崩溃。
- 地址改变时提示重新识别 / 重新读取，避免旧页面配新地址。

## 实测

- API：3 张，`API 山间 / API 海边 / API 城市`。
- 普通 HTML：自动识别 `article.wall-item` + `h2.title`，3 张，`HTML 暮色 / HTML 花海 / HTML 湖光`。
- 登录网页：真实登录后自动识别 `div.card` + `h2.title`，2 张，`登录收藏一 / 登录收藏二`。
- 自动识别、API 预览、Web 预览 Cookie、HTML/Web 后端与集成回归全部通过。

## 下载

- `Paperly_v1.1.0_portable.exe`（Windows 10 / 11 单文件便携版）
- 大小：228,310,278 字节
- SHA256：`8EAC8FD5D5FAF419AE8B3E3C52DD0761222C28DCCFC8C0A9E31EE0F668F6ECB5`

> 首次启动会先解压，之后直接双击即可。若 SmartScreen 提示未知发布者，选择「更多信息 → 仍要运行」。
