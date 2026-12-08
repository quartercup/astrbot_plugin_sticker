# 表情包库 · `astrbot_plugin_sticker` v1.3.2

面向 [AstrBot](https://github.com/AstrBotDevs/AstrBot)（`>=4.0,<5`）的表情包库插件：**自动收集群聊表情并去重入库，回复时按概率附带表情包**。

> [!IMPORTANT]
> **适用环境**：兼容 AstrBot `>=4.0,<5`，支持 `aiocqhttp`（OneBot v11，如 [AstrWeChat](https://github.com/CMKH1337/Astrwechat)）平台；可与 [`astrbot_plugin_reply_gate_ai`](https://github.com/quartercup/astrbot_plugin_reply_gate_ai) 直接共存，无需修改对方代码。

---

## 核心功能

- **自动收集与去重**：白名单会话内收到他人发送的表情时按 SHA-256 去重存至本地库；开启 `store_emoji_only` 时严格依据 `[表情]` / `[动画表情]` 标记或 OneBot 表情属性入库，不误收普通照片/截图，也不收录机器人自身消息。
- **回复按概率附带表情（支持 GIF 动图）**：通过 `on_decorating_result` 钩子在回复时按概率附带表情（静态图走 `Image`，`.gif` 动图自动走 `File` 保留动画效果），支持群内冷却、避免连发同一张、与文字同发或单独补发。
- **手动与 AI 自动打标签**：支持在管理页手动编辑标签，也支持调用 AstrBot 当前模型自动生成标签（有字优先抄字，无字写情绪/场景，最多 3 个）。
- **Web 管理页（「表情包库」）**：浏览本地表情、查看统计、手动改标签、触发/查看自动打标签进度及删除表情。

---

## 安装与最小配置

### 1. 安装
- **方式一（推荐）**：AstrBot WebUI → 插件管理 → **从 GitHub 安装**，填入：
  ```text
  https://github.com/quartercup/astrbot_plugin_sticker
  ```
- **方式二**：前往 [Releases](https://github.com/quartercup/astrbot_plugin_sticker/releases) 下载 `astrbot_plugin_sticker_v1.3.2.zip`，解压至 `data/plugins/astrbot_plugin_sticker` 后重载插件。
- **依赖**：无额外依赖。

### 2. 配置项（以 `_conf_schema.json` 与 `main.py` 为准）

| 分组 | 配置项 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| 总开关 `enabled` | `enabled` | `true` | 启用表情包库（关闭后不收不发，保留本地文件） |
| 收集 `collect` | `collect` | `true` | 自动收集白名单会话中的图片（SHA-256 去重） |
| 收集 `collect` | `max_size_mb` | `5` | 单张大小上限（`1` ~ `20` MB） |
| 收集 `collect` | `store_emoji_only` | `true` | 只收 `[表情]`，忽略普通照片与截图 |
| 发送 `send` | `sticker_probability` | `0.15` | 每次回复附带一张表情的概率（`0` ~ `1`） |
| 发送 `send` | `cooldown_seconds` | `120` | 同一会话两张自动表情之间的冷却秒数 |
| 发送 `send` | `send_with_text` | `true` | 开：与文字同发；关：纯文字回复后单独补发 |
| 发送 `send` | `avoid_repeat` | `true` | 同一会话避免连续两次发同一张 |
| 范围 `scope` | `umo_whitelist` | — | 生效会话 UMO 白名单（支持 `*` 前缀匹配） |
| 范围 `scope` | `admin_ids` | — | 管理员 ID 列表（用于执行 `/表情 打标签`） |

---

## 常用指令

| 指令 | 别名 | 权限 | 说明 |
| :--- | :--- | :--- | :--- |
| `/表情` | — | 所有人 | 随机发送一张库内表情包 |
| `/表情 数量` | `count`、`统计` | 所有人 | 查看库内表情包总数量 |
| `/表情 打标签` | `autotag`、`自动标签` | 管理员 | 后台为未打标签的表情包自动生成标签 |

---

## Web 管理页与数据目录

- **入口**：AstrBot WebUI → 插件 → **表情包库**（`views/stickers/`）。
- **运行时数据**：保存在 `data/plugin_data/astrbot_plugin_sticker/`，包含 `library/`（按 SHA-256 命名的表情文件）与 `index.db`（SQLite 索引与标签）。

---

## 配套插件

- [astrbot_plugin_reply_gate_ai](https://github.com/quartercup/astrbot_plugin_reply_gate_ai)：群聊回复闸门（轻量 AI 语境判断、防刷屏合并、图片门控、联网检索与长期记忆），可直接共存。
