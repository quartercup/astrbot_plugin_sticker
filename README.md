# 表情包库 · `astrbot_plugin_sticker` v1.3.1

面向 [AstrBot](https://github.com/AstrBotDevs/AstrBot)（`>=4.0,<5`）的表情包库插件：自动收集群聊表情并去重入库、支持手动/AI 自动打标签、回复时按概率附带表情包，并内置 Web 管理页。

可与 `astrbot_plugin_reply_gate` / `astrbot_plugin_reply_gate_ai` 直接共存，无需修改对方代码。

---

## 核心功能

- **自动收集与去重**：白名单会话内收到图片或表情时，按 SHA-256 内容哈希去重存入本地库，同一张图只存一次；支持设置只收 `[表情]`（过滤普通照片/截图）及单张大小上限。
- **回复按概率附带表情**：通过 `on_decorating_result` 钩子在机器人回复时按概率附上一张表情，支持群内冷却时间、避免连发同一张、与文字同发或单独发送。
- **标签与 AI 自动打标签**：支持为表情包打标签（有明显文字优先提取文字，无文字则标注适用场景/情绪，最多 3 个标签），既可在 Web 管理页手动编辑，也可由管理员通过指令一键批量自动打标签。
- **内置 Web 管理页**：在 AstrBot WebUI → 插件 → **表情包库** 中浏览已收集的表情包、查看统计、手动编辑标签、触发/查看自动打标签进度或删除表情。

---

## 安装

**无额外依赖**（仅使用 Python 标准库与 AstrBot 内置接口）。

1. 前往 [Releases](https://github.com/quartercup/astrbot_plugin_sticker/releases) 下载 `astrbot_plugin_sticker_v1.3.1.zip`，解压到 AstrBot 的 `data/plugins/astrbot_plugin_sticker` 目录，然后在 AstrBot 后台重载插件；
2. 或直接克隆到 `data/plugins/` 目录后重载：
   ```bash
   git clone https://github.com/quartercup/astrbot_plugin_sticker.git data/plugins/astrbot_plugin_sticker
   ```

---

## 配置说明

在 AstrBot 插件配置面板中可调整以下分组参数（以 `_conf_schema.json` 与 `main.py` 实际读取项为准）：

### 1. 总开关（`enabled`）
| 配置项 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `enabled` | bool | `true` | 启用表情包库；关闭后既不收图也不发表情，本地库文件保留 |

### 2. 收集（`collect`）
| 配置项 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `collect` | bool | `true` | 是否自动收集白名单会话中的图片（按 SHA-256 去重） |
| `max_size_mb` | int | `5` | 单张图片大小上限（MB，范围 `1` ~ `20`），超出不入库 |
| `store_emoji_only` | bool | `true` | 只收带有 `[表情]` 标记的图片，普通照片/截图不入库 |

### 3. 发送（`send`）
| 配置项 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `sticker_probability` | float | `0.15` | 每次回复附带一张表情的概率（`0` ~ `1`，`0` 为从不自动附） |
| `cooldown_seconds` | float | `120` | 同一会话两张自动表情之间的冷却秒数（`0` 视为无冷却） |
| `send_with_text` | bool | `true` | 开启时文字与表情一起发；关闭时只在纯文字回复后额外补发一条 |
| `avoid_repeat` | bool | `true` | 同一会话避免连续两次抽到同一张表情 |

### 4. 范围（`scope`）
| 配置项 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `umo_whitelist` | list | — | 生效会话 UMO 白名单（支持 `*` 或前缀 `*` 通配） |
| `admin_ids` | list | — | 管理员账号 ID 列表（用于执行 `/表情 打标签` 等管理操作） |

---

## 指令

| 指令 | 别名 | 权限 | 说明 |
| :--- | :--- | :--- | :--- |
| `/表情` | — | 所有成员 | 从表情包库随机发送一张表情 |
| `/表情 数量` | `/表情 count`、`/表情 统计` | 所有成员 | 查看当前库内表情包总数量 |
| `/表情 打标签` | `/表情 autotag`、`/表情 自动标签` | 管理员 | 在后台为尚未打标签的表情包自动生成标签 |

---

## 管理页入口

打开 AstrBot WebUI → **插件** → **表情包库**（对应插件视图 `views/stickers/`），即可进行：
- 分页浏览本地表情包与查看库统计；
- 手动修改单张表情包标签；
- 一键启动/重跑 AI 自动打标签并查看实时进度；
- 删除不需要的表情包。

---

## 目录结构

```text
astrbot_plugin_sticker/
├── main.py                  # 插件主逻辑（收集、发送钩子、指令与 Web API）
├── metadata.yaml            # 插件元信息（v1.3.1，兼容 AstrBot >=4.0,<5）
├── _conf_schema.json        # 插件配置面板结构定义
├── README.md                # 插件说明文档
├── .gitignore               # 排除 __pycache__/、library/、*.db、data/、*.log、.env 等
└── views/
    └── stickers/
        ├── index.html       # Web 管理页模板
        └── app.js           # Web 管理页前端逻辑
```

运行时数据默认保存在 AstrBot 的 `data/plugin_data/astrbot_plugin_sticker/`：
- `library/`：按 SHA-256 命名的本地表情文件
- `index.db`：SQLite 索引数据库（来源、时间、使用次数、标签）

---

## 版本记录

- **v1.3.1**：支持收集去重、按概率/冷却附带表情、`/表情` 指令家族、AI 自动打标签及内置 Web 管理页（「表情包库」）。
