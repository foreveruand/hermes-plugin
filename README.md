# hermes-plugin

自用的 Hermes Agent 插件集，从内网版本脱敏后独立发布。所有密钥、口令都走环境变量或 Hermes 配置（`config.yaml` / `.env`），本仓库不包含任何真实凭据、内网地址或个人数据。

## 插件一览

| 插件 | 说明 |
|---|---|
| airss | RSS 订阅抓取、AI 分组总结与多平台推送（含 Telegram / Webhook）；订阅级总结开关 `ai_summary_enabled` 决定文章进分组定时总结还是逐条推送，提示词优先级为分组自定义 > 展板全局 > 内置默认；`dashboard/` 是「RSS 展板」仪表盘页签（展板/订阅源/总结/设置四页），数据直接读写 airss 本地库，可查看和修改全部订阅配置（名称、URL、抓取间隔、分组、关键词、Cookies、图片上限、代理、总结/暂停）、分组排期与提示词；订阅源按分组折叠管理，分组可就地重命名、删除空分组（与 `/rssgroup` 命令同一套规则），分组可设「不在全部分组展示」，推送接收端可绑定/移除，支持 OPML 导入导出；设置页集中配置全局总结提示词、全局翻译（目标语言、自动翻译、翻译模型）与 AI 过滤运行参数；AI 总结/过滤的模型、provider 与思考等级统一由 Hermes 辅助模型 `airss_summary` / `airss_filter` 决定（jev 走 typesafe-jev provider）；AI 主题过滤的参考文章只取同一订阅源（跨订阅重复由入库确定性判重处理）；展板支持可关闭的滚动自动已读、按当前筛选标已读、最新/最早排序与游标翻页、单篇标未读、文章翻译与注解、订阅在展板的显示/隐藏；无图条目可按目标页元数据（og:image）补封面并缓存；识别 PornHub / YouTube / Vimeo / Bilibili 等视频链接时，文章详情可用官方嵌入播放器在面板内播放 |
| audio-extract | 无损视频切片、Whisper 音频提取与字幕同步 |
| idle-compaction | 空闲上下文压缩（修复 Issue #79357 的时钟重置问题） |
| imap-watcher | IMAP IDLE 实时邮件到达提醒，多账号多文件夹单连接复用 |
| media-downloader | yt-dlp / gallery-dl 统一下载 + ASMR.ONE 管线 + 百度网盘加密中转（bdpan handoff） |
| nikke-tracker | NIKKE 养成看板：海报墙、四部位词条编辑、洗条建议、主/副词条校核与头像上传；依赖 `skills/productivity/nikke-tracker` |
| qbittorrent-manager | 从 Hermes 管理 qBittorrent 种子、标签与 RSS 规则 |
| raw-shell | `/raw <命令>`（同义 `/shell`，后者不受旧 `quick_commands.raw` 抢占）在网关宿主直接执行 shell（不经过 LLM）；插件不做用户认证，任何能到达网关的会话都可执行，请用网关自身的配对/用户限制控制访问 |
| vibeguard | 模型边界本地脱敏：站点、设备等敏感实体名映射为固定代号，证件号、手机号替换为随机假值，本地工具与最终答复时还原 |

AIRSS 的抓取、过滤、总结、推送及阅读器的封面解析和翻译由所属 profile 的 gateway 或其托管的插件宿主执行，同一数据库同时只有一个执行者。面板和工具按任务 ID 查询结果；gateway 未运行时任务保留在队列中。隔离模式下 Hermes 不提供原生 Telegram 按钮回调，可使用斜杠命令或工具触发抓取。

订阅源可在 AI 过滤设置中启用「凑满批次后审核」。启用前须在全局 AI 过滤设置中将每批文章数设为正数；新文章按订阅源累计，审核前不展示、不推送。关闭累计模式或该源 AI 过滤时，剩余待审文章会立即审核；审核失败时文章继续等待，不会直接放行。

## 仓库结构

与官方插件仓库 NousResearch/hermes-official-plugins 相同的布局：每个插件是仓库根目录下一个自包含目录，目录名即插件名，内含 `plugin.yaml` 清单与代码。Hermes 按 `仓库 + 子目录` 安装单个插件时只会拉取该目录。

```
hermes-plugin/
├── hermes-pack.yaml        # 插件包清单：一键安装全部插件（钉死到确切提交）
├── airss/                  # 每个目录是一个完整插件
│   ├── plugin.yaml
│   ├── __init__.py
│   ├── dashboard/          # 仪表盘扩展（RSS 展板）
│   └── tests/
├── audio-extract/
├── idle-compaction/
├── imap-watcher/
├── media-downloader/
├── nikke-tracker/          # 依赖 nikke-tracker 技能的 Dashboard 扩展
├── qbittorrent-manager/
├── raw-shell/
│   ├── plugin.yaml
│   ├── __init__.py
│   ├── README.md
│   └── tests/
└── vibeguard/
```

## 安装

**一键全装（插件包）**——把本仓库克隆到本地后，在仓库根目录执行（`hermes-pack.yaml` 把每个插件钉死到确切提交，安装前有审阅屏）：

```bash
hermes plugins pack show ./hermes-pack.yaml     # 预览
hermes plugins pack install ./hermes-pack.yaml  # 审阅 → 确认 → 逐个安装
```

**单个安装**（以 airss 为例，其余把子目录换成对应插件名）：

```bash
hermes plugins install foreveruand/hermes-plugin/airss --enable
# 等价的完整 URL 形式：
hermes plugins install https://github.com/foreveruand/hermes-plugin/tree/main/airss --enable
```

装完按各插件 `plugin.yaml` 的 `config_schema` 在 Hermes 配置里填写参数。带 `dashboard/` 子目录的插件（airss 的「RSS 展板」、nikke-tracker 的「NIKKE 养成」）会给旧 Web 仪表盘（`hermes dashboard`，已弃用）注册页签，安装后需重启 dashboard 才会挂载后端路由；同时这两个插件自带 `desktop/plugin.js`，给 Hermes Desktop / gateway Webapp 注册同名页面（airss 的 `desktop/plugin.js` 由 `desktop/build.py` 从 dashboard bundle 机械生成，改 bundle 后要重新生成），安装后在 Capabilities → Plugins 里打开对应插件的桌面半边即可。

**私有仓库凭据**：本仓库是私有仓库，`hermes plugins install` 非交互克隆，需要在运行 Hermes 的机器上预先备好一种凭据——Hermes `.env` 里的 `GITHUB_TOKEN`/`GH_TOKEN`、`gh auth login` 的登录态、git 凭据助手，或改用 SSH 地址并把钥匙放进 ssh-agent。

**手动安装**：把对应插件目录复制到 `~/.hermes/plugins/`，再 `hermes plugins enable <name>` 即可。

## 配置与密钥

- 敏感项（机器人 token、qBittorrent 账号密码、IMAP 口令、RSSHub 访问密钥等）一律通过环境变量或 Hermes 配置注入，代码里的默认值均为占位或空。
- 路径类默认值（媒体库、录制目录等）是通用占位路径，请按自己的环境修改。

## 脱敏说明

本仓库由内网在用版本过滤而来：移除了内网 IP、真实 NAS 目录结构、工作文档示例与个人作者署名，替换为占位值；功能代码与在用版本一致（airss 的展板为新增）。
