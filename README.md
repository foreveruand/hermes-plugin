# hermes-plugin

自用的 Hermes Agent 插件集，从内网版本脱敏后独立发布。所有密钥、口令都走环境变量或 Hermes 配置（`config.yaml` / `.env`），本仓库不包含任何真实凭据、内网地址或个人数据。

## 插件一览

| 插件 | 说明 |
|---|---|
| airss | RSS 订阅抓取、AI 分组总结与多平台推送（含 Telegram / Webhook）；订阅级总结开关 `ai_summary_enabled` 决定文章进分组定时总结还是逐条推送，提示词优先级为分组自定义 > 展板全局 > 内置默认；`dashboard/` 是「RSS 展板」仪表盘页签（今日焦点/展板/图片/订阅源/AI 日志/设置），数据直接读写 airss 本地库，可查看和修改全部订阅配置（名称、URL、抓取间隔、分组、关键词、Cookies、图片上限、代理、总结/标题评分/排除焦点）与分组设置（评分提示词、个人兴趣偏好、攒批/过滤参数、总结排期与提示词）；订阅源按分组折叠管理，分组可就地重命名、删除空分组（与 `/rssgroup` 命令同一套规则），分组可设「不在全部分组展示」并批量设置三个 AI 开关，推送接收端可绑定/移除，支持 OPML 导入导出；设置页集中配置智能阅读开关、全局评分提示词、攒批/过滤参数、焦点参数、全局总结提示词、全局翻译与清理/日志设置；标题评分使用 Hermes 辅助模型 `airss_reading`，总结与焦点使用 `airss_summary`；展板支持可关闭的滚动自动已读、按当前筛选标已读、智能/最新/最早排序与游标翻页、单篇标未读、文章翻译与注解、订阅在展板的显示/隐藏；无图条目可按目标页元数据（og:image）补封面并缓存；识别 PornHub / YouTube / Vimeo / Bilibili 等视频链接时，文章详情可用官方嵌入播放器在面板内播放 |
| audio-extract | 无损视频切片、Whisper 音频提取与字幕同步 |
| idle-compaction | 空闲上下文压缩（修复 Issue #79357 的时钟重置问题） |
| imap-watcher | IMAP IDLE 实时邮件到达提醒，多账号多文件夹单连接复用 |
| media-downloader | yt-dlp / gallery-dl 统一下载 + ASMR.ONE 管线 + 百度网盘加密中转（bdpan handoff） |
| nikke-tracker | NIKKE 养成看板：海报墙、四部位词条编辑、洗条建议、主/副词条校核与头像上传；依赖 `skills/productivity/nikke-tracker` |
| qbittorrent-manager | 从 Hermes 管理 qBittorrent 种子、标签与 RSS 规则 |
| raw-shell | `/raw <命令>`（同义 `/shell`，后者不受旧 `quick_commands.raw` 抢占）在网关宿主直接执行 shell（不经过 LLM）；插件不做用户认证，任何能到达网关的会话都可执行，请用网关自身的配对/用户限制控制访问 |
| vibeguard | 模型边界本地脱敏：站点、设备等敏感实体名映射为固定代号，证件号、手机号替换为随机假值，本地工具与最终答复时还原 |

### AIRSS 智能阅读

- 默认打开「今日焦点」。在「设置」手动开启智能阅读，标题评分使用 Hermes 独立辅助模型 `airss_reading`；焦点事件聚合与概况生成和每日总结共用 `airss_summary`。首次只纳入近 24 小时合格未读和之后新增的文章；重启或重新开启不重置边界。模型不可用时保留待分析文章，新文章仍立即可读。标题评分和焦点调用可在 AI 日志查看。
- 只有开启「参与标题评分」的订阅源参与新的标题评分；关闭后保留已有评分，不再发起新评分。每组默认攒满 100 篇，或最早候选等待 6 小时且至少有 10 篇时分析。可设置全局参数，低频组可单独设为 10 篇 / 6 小时 / 最少 2 篇。图片分组同样适用；展板已读或任何接收端推送成功即退出等待。推送与每日总结无需等待评分。
- 「展板」保留逐篇阅读。紧凑视图在电脑上悬停预览、点击右侧阅读，手机点击全屏阅读。智能排序按内容价值 70% + 个人兴趣 30%，没有分组偏好时仅用内容价值。刷新后应用新评分。开启订阅源「参与标题评分」后，综合评分低于分组过滤最低分的文章移入「已过滤」（等于阈值保留，未评分不隐藏）；改阈值、关开关或改分组继承后立即重新判断，不再次调用模型。可主动请 Hermes 用 `rss_articles` 分页查看某组的喜欢和不感兴趣反馈、查看已过滤文章，用 `rss_group` 读取或修改该组策略；修改仅影响之后的批次，不从点击、收藏或已读自动学习。
- 阅读时后台同步更新数量，不自动重排当前展板或图片列表，避免文章位置跳动。再次点击当前的「展板」或「图片」页签可返回顶部并加载最新文章、排序和过滤结果。
- 「展板」和「图片」可单独筛选「喜欢」和「不感兴趣」，包含已被评分或历史 AI 过滤的反馈条目。取消标记后，条目会从该筛选结果移除。
- 「图片」的卡片视图为瀑布流：固定列数、按页面宽度自动确定（横板图片在最小列宽下可看清），卡片宽度等于列宽，图片高度随原图比例纵向伸展，标题显示一行。工具栏可选小图、中图、大图控制最小列宽（默认中图 300px），浏览器记忆列宽档位。点图片打开灯箱，左右方向键按当前列表切换封面，`+`、`-` 缩放，`0` 复位，`Esc` 关闭。可收藏当前文章，点击标题或灯箱中的「文章」阅读正文。浏览大图与打开文章一样会标记已读。
- 「今日焦点」按组展示最新报道在近 24 小时内的事件，按最高报道分排序，默认最低 80 分、每组最多 10 个。候选还需完成评分、未被评分过滤、不属于历史 AI 过滤，且订阅源未开启「排除焦点总结」。仅入选后生成概况，默认最多取 3 篇已有正文、每篇 1000 字；可在设置调整。排除焦点或评分过滤使报道失去资格时，关联报道、事件最高分和有效报道数量立即重算，包含失效内容的旧概况不再展示并在下一次刷新重建。卡片按可用宽度分列，点击概况可查看全文，相关报道默认折叠，手动展开后刷新保留状态。
- 「今日焦点」勾选「仅看未读」后，每组先排除全部已读的事件，再取分数最高的事件。浏览器记住此选择；取消勾选即可回看。
- 全局及分组的标题评分、每日总结提示词和分组个人兴趣偏好均可用「AI 请求」改写。修改要求和当前编辑内容会发送给 `airss_reading`，提示词留空时使用继承或内置值。结果回填后可撤销，手动保存才生效。面板需要支持 `dashboard_backend` 服务注入的 Hermes 版本。
- 「订阅源 → 分组设置 → 个人兴趣偏好 → 根据反馈优化」可手动生成偏好建议。点击「生成建议」后，将当前偏好和本组可见文章的标题、反馈标记发送给 `airss_reading`，喜欢、不感兴趣和收藏各按抓取时间取最近 20 篇，重合文章合并。确认回填后可继续编辑，保存才影响后续兴趣评分。
- 上述五类编辑框的「历史版本」按分组和用途分别保存最近 10 个版本（含清空或恢复继承）。从本次升级后首次在面板修改时开始记录，可将任意两个版本或当前草稿并排对比。恢复仅替换编辑框，保存后生效。
- 「订阅源」中各分组的「设置」管理标题评分提示词、个人兴趣偏好、每批数量/最长等待/最低数量/过滤最低分、每日总结提示词与排期。分组未设置的参数继承全局；过滤最低分为 0 是有效覆盖，不会被当作继承。图片分组只决定阅读入口，同样参与评分、排序、过滤与焦点；隐藏订阅在两页均不显示。

AIRSS 的抓取、总结、推送及阅读器的封面解析和翻译由所属 profile 的 gateway 或其托管的插件宿主执行，同一数据库同时只有一个执行者。面板和工具按任务 ID 查询结果；gateway 未运行时任务保留在队列中。隔离模式下 Hermes 不提供原生 Telegram 按钮回调，可使用斜杠命令或工具触发抓取。

旧版独立 AI 过滤（`airss_filter` / JEV、订阅级过滤提示词与参考数量、累计批次审核）已移除；数据库升级会把待审文章解除隐藏、清理旧批次队列元数据，同时保留历史过滤结果和 AI 请求日志。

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
- `imap-watcher` 优先读取 `<profile>/data/imap-watcher/config.json`，兼容原有的 `<profile>/email_accounts.json`；邮件水位线及去重队列保存在 `<profile>/data/imap-watcher/`，首次启动时沿用原有缓存。已发送的去重记录保留 30 天；推送结果无法确认时，插件不会再次调用 `hermes send`，Hermes 适配器自身的重试策略仍然适用。

## 脱敏说明

本仓库由内网在用版本过滤而来：移除了内网 IP、真实 NAS 目录结构、工作文档示例与个人作者署名，替换为占位值；功能代码与在用版本一致（airss 的展板为新增）。
