# 表情包库 · astrbot_plugin_sticker v1.3.1

把群里发过的图存起来，让机器人也能发表情包。

- **收集**：白名单会话里任何人发的图片都存进本地库，按内容哈希去重
- **发送**：回复时按概率往消息里附一张（`on_decorating_result` 钩子）
- **手动**：`/表情` 发一张，`/表情 数量` 看库存

> 和 `reply_gate_ai` **共存**：本插件 `priority=200`，比 reply_gate 的 100 先跑，
> 收完图就放行；发表情用的是发送前钩子，不受 `stop_event` 影响。**不需要改 reply_gate**。

---

## 管理页（WebUI）

插件自带一个独立页面，在 WebUI → 插件 → 表情包库 → **表情包库** 里打开：

- 网格预览所有表情（一次 12 张，翻页）
- 每张显示来源、文件大小、被用过几次
- 鼠标悬停右上角「删除」→ 二次确认 → 连文件一起删
- 顶部「自动标签」：给还没标签的表情批量打标（图里有字就用字，没字写使用场景），
  右下角显示进度，跑完自动刷新
- 顶部显示总数和占用空间，右下角有刷新

实现上是 `views/stickers/index.html` + `app.js`，后端走这些接口：

| 接口 | 方法 | 作用 |
| --- | --- | --- |
| `list?offset=&limit=` | GET | 分页列表（图片以 base64 返回，前端直接显示） |
| `delete` | POST | 传 `{hashes: [...]}`，删记录 + 删文件 |
| `stats` | GET | 总数和占用空间 |
| `tag` | POST | 传 `{hash, tags}`，手动改标签 |
| `autotag` | POST | 后台批量打标签（默认只补没标签的，`force:true` 全部重打） |
| `autotag/status` | GET | 进度：`{running,total,done,ok,fail}` |

> 为什么图片走 base64 而不是外链：插件页面在受限 iframe 里，拿不到 Dashboard 的登录态，
> 又不能直接引用插件数据目录。一次 12 张、缩略图级别，够用。

---

## 安装

1. `astrbot_plugin_sticker/` 放进 `AstrBot/data/plugins/`（或 WebUI 上传 zip）
2. 重载插件 → 配置里填「生效的会话」
3. 让人在群里发几张图 → `/表情 数量` 看有没有收进去

数据目录（自动创建）：

```
data/plugin_data/astrbot_plugin_sticker/
├── library/<sha256 前 32 位>.jpg|png|gif|webp
└── index.db          # 来源、时间、使用次数
```

---

## 配置

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `enabled` | `true` | 总开关 |
| `collect` | `true` | 自动收集图片 |
| `max_size_mb` | `5` | 单张上限，超了不收 |
| `sticker_probability` | `0.15` | 每次回复附一张的概率 |
| `cooldown_seconds` | `120` | 同群两张表情的最小间隔 |
| `send_with_text` | `true` | 允许文字+表情一起发 |
| `umo_whitelist` | `["Gemini:GroupMessage:1849123520"]` | 只在这些会话里收/发 |
| `admin_ids` | `["1605536963"]` | 预留 |

---

## 指令

| 指令 | 作用 |
| --- | --- |
| `/表情` | 随机发一张库里的图 |
| `/表情 数量` | 看库存 |
| `/表情 打标签` | 管理员：后台给没标签的表情批量打标签 |

---

## 和其它功能的关系

- **和 reply_gate**：各管各的。reply_gate 决定“说不说”，本插件决定“说完要不要配张图”。
  两个插件的 `umo_whitelist` 要一致，否则会出现“这个群不收集但发表情”的错位。
- **和 AstrWeChat**：图片能不能收到原图，取决于 AstrWeChat 的「附件目录」有没有配到
  AstrBot 的 `data/temp`。只给缩略图 URL 的话，存进库的也是缩略图。

---

## 已知限制

- 存的是**图片文件**，不解析内容；微信的“收藏表情”如果传过来是图片，一样能存。
- 只收白名单会话；跨群不共享（每个群独立收集）。
- 机器人**不会挑**——随机发。要“看语境发表情”，得让模型参与，那是下一步的事。
- 库会一直变大，定期清理 `library/` 和 `index.db` 里的记录即可。
