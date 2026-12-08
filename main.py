"""astrbot_plugin_sticker —— 收集群里的图和表情包，让机器人也能发表情包。

三件事：
    1. 收集：群里（白名单内）任何人发的图片都存进本地库，按内容哈希去重
    2. 发送：回复时按概率追加一张表情包（on_decorating_result 钩子，不动别家插件）
    3. 手动：/表情 发一张、/表情 数量 看统计

存储：
    data/plugin_data/astrbot_plugin_sticker/
        library/<sha256 前 32 位>.<ext>   图片本体
        index.db                          sqlite 索引（来源、时间、使用次数）

和 reply_gate 的关系：
    reply_gate 会 stop_event，但本插件用 priority=200 先收图、用钩子补图，
    所以两边不用互相 import，也不用改 reply_gate。

API 基线：AstrBot v4.29.4（v4.25+ 兼容）
    - filter.event_message_type(..., priority=200)
    - filter.on_decorating_result()：发送前改 result.chain
    - Comp.Image.fromFileSystem(path)
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import random
import re
import sqlite3
import time
from pathlib import Path

from astrbot.api.event import AstrMessageEvent, filter

try:
    from astrbot.api.web import error_response, json_response, request
except Exception:  # pragma: no cover - 老版本没有 web API
    error_response = json_response = request = None
from astrbot.api.star import Context, Star

try:
    from astrbot.api import logger as _api_logger
except Exception:  # pragma: no cover
    _api_logger = logging.getLogger("astrbot")

try:
    import astrbot.api.message_components as Comp
except Exception:  # pragma: no cover - 老版本兜底
    Comp = None

PLUGIN_DIR = "astrbot_plugin_sticker"
DEFAULTS = {
    "enabled": True,
    "collect": True,
    "store_emoji_only": True,
    "avoid_repeat": True,
    "umo_whitelist": ["Gemini:GroupMessage:1849123520"],
    "admin_ids": ["1605536963"],
    "max_size_mb": 5,
    "sticker_probability": 0.15,
    "cooldown_seconds": 120,
    "send_with_text": True,
}

_MAGIC = (
    (b"\xff\xd8\xff", "jpg"),
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"GIF8", "gif"),
)

# 自动打标签的提示词：有字用字，没字写场景
_AUTOTAG_PROMPT = """看这张表情包，给它打标签，用来在群聊里挑表情。

规则：
1. 图里有明显文字（大字、气泡、字幕），优先把文字本身当标签，原样抄，别改写；
2. 没有文字，就写它适合什么场景/情绪（比如：无语、嘲讽、惊讶、求饶、得意、困惑、撒娇、骂人、庆祝）；
3. 最多 3 个标签，用顿号「、」分隔，总长不超过 20 字；
4. 只输出标签，不要解释、不要句号、不要引号。"""


def _clean_tag(text: str) -> str:
    """把模型返回的标签收拾干净。"""
    line = (text or "").strip()
    if not line:
        return ""
    line = line.splitlines()[0].strip()
    line = re.sub(r"^(标签|tags?)\s*[:：]\s*", "", line, flags=re.I)
    line = line.replace(",", "、").replace("，", "、").replace(" ", "")
    line = line.strip("\"'`*“”「」『』。.")
    # 太多顿号就只留前三个
    parts = [p for p in line.split("、") if p.strip()]
    return "、".join(parts[:3])[:40]


def _num(raw: dict, key: str, default: float, lo: float, hi: float) -> float:
    try:
        value = float(raw.get(key, default))
    except (TypeError, ValueError):
        return float(default)
    return max(lo, min(hi, value))


class Config:
    def __init__(self, raw: dict | None = None) -> None:
        raw = dict(raw or {})
        self.enabled = bool(raw.get("enabled", DEFAULTS["enabled"]))
        self.collect = bool(raw.get("collect", DEFAULTS["collect"]))
        self.store_emoji_only = bool(raw.get("store_emoji_only",
                                             DEFAULTS["store_emoji_only"]))
        self.avoid_repeat = bool(raw.get("avoid_repeat",
                                         DEFAULTS["avoid_repeat"]))
        self.whitelist = Config._list(raw.get("umo_whitelist"),
                                      DEFAULTS["umo_whitelist"])
        self.admins = {str(x) for x in Config._list(raw.get("admin_ids"),
                                                    DEFAULTS["admin_ids"])}
        self.max_bytes = int(_num(raw, "max_size_mb",
                                  DEFAULTS["max_size_mb"], 1, 20) * 1024 * 1024)
        self.probability = _num(raw, "sticker_probability",
                                DEFAULTS["sticker_probability"], 0.0, 1.0)
        self.cooldown = _num(raw, "cooldown_seconds",
                             DEFAULTS["cooldown_seconds"], 0, 3600)
        self.with_text = bool(raw.get("send_with_text",
                                      DEFAULTS["send_with_text"]))

    @staticmethod
    def _list(value, default):
        if value is None or value == "":
            return list(default)
        if isinstance(value, str):
            parts = [p.strip() for p in value.replace(";", ",").split(",")]
        elif isinstance(value, (list, tuple, set)):
            parts = [str(p).strip() for p in value]
        else:
            return list(default)
        parts = [p for p in parts if p]
        return parts or list(default)


class Store:
    """图片本体 + sqlite 索引。每次操作开一个连接，避免跨线程共享。"""

    def __init__(self, root: Path) -> None:
        self.lib = root / "library"
        self.db_path = root / "index.db"
        self.ok = False
        try:
            self.lib.mkdir(parents=True, exist_ok=True)
            self._init()
            self.ok = True
        except Exception:  # noqa: BLE001
            logging.getLogger("astrbot").exception("sticker 库初始化失败")

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self) -> None:
        conn = self._conn()
        try:
            with conn:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS sticker ("
                    " hash TEXT PRIMARY KEY,"
                    " path TEXT NOT NULL,"
                    " ext TEXT,"
                    " size INTEGER,"
                    " sender_id TEXT,"
                    " sender_name TEXT,"
                    " umo TEXT,"
                    " created_at REAL NOT NULL,"
                    " used_count INTEGER DEFAULT 0,"
                    " last_used REAL DEFAULT 0)",
                )
                try:
                    conn.execute(
                        "ALTER TABLE sticker ADD COLUMN tags TEXT DEFAULT ''")
                except Exception:  # noqa: BLE001 - 列已存在
                    pass
        finally:
            conn.close()

    def _add(self, sha: str, path: str, ext: str, size: int,
             sender_id: str, sender_name: str, umo: str) -> bool:
        conn = self._conn()
        try:
            with conn:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO sticker"
                    "(hash, path, ext, size, sender_id, sender_name, umo, created_at)"
                    " VALUES(?,?,?,?,?,?,?,?)",
                    (sha, path, ext, size, sender_id, sender_name, umo, time.time()),
                )
                return cur.rowcount > 0
        finally:
            conn.close()

    def _count(self) -> int:
        conn = self._conn()
        try:
            return int(conn.execute("SELECT COUNT(*) FROM sticker").fetchone()[0])
        finally:
            conn.close()

    def _random(self) -> dict | None:
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT hash, path FROM sticker ORDER BY RANDOM() LIMIT 1"
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def _list(self, offset: int, limit: int) -> tuple[int, list[dict]]:
        conn = self._conn()
        try:
            total = int(conn.execute("SELECT COUNT(*) FROM sticker").fetchone()[0])
            rows = conn.execute(
                "SELECT hash, path, ext, size, sender_name, created_at,"
                " used_count, COALESCE(tags,'') AS tags"
                " FROM sticker ORDER BY created_at DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
            return total, [dict(row) for row in rows]
        finally:
            conn.close()

    def _set_tags(self, sha: str, tags: str) -> bool:
        conn = self._conn()
        try:
            with conn:
                cur = conn.execute(
                    "UPDATE sticker SET tags=? WHERE hash=?", (tags, sha))
                return bool(cur.rowcount)
        finally:
            conn.close()

    def _by_tag(self, tag: str) -> list[dict]:
        conn = self._conn()
        try:
            rows = conn.execute(
                "SELECT hash, path, tags FROM sticker"
                " WHERE tags LIKE ? ORDER BY RANDOM() LIMIT 50",
                (f"%{tag}%",),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def _all_for_tag(self, only_untagged: bool) -> list[dict]:
        sql = ("SELECT hash, path, COALESCE(tags,'') AS tags FROM sticker"
               + (" WHERE COALESCE(tags,'')=''" if only_untagged else "")
               + " ORDER BY created_at ASC")
        conn = self._conn()
        try:
            return [dict(r) for r in conn.execute(sql).fetchall()]
        finally:
            conn.close()

    def _delete(self, hashes: list[str]) -> tuple[int, list[str]]:
        if not hashes:
            return 0, []
        marks = ",".join("?" * len(hashes))
        conn = self._conn()
        try:
            rows = conn.execute(
                f"SELECT path FROM sticker WHERE hash IN ({marks})", hashes,
            ).fetchall()
            with conn:
                cur = conn.execute(
                    f"DELETE FROM sticker WHERE hash IN ({marks})", hashes,
                )
                removed = int(cur.rowcount or 0)
            return removed, [row["path"] for row in rows]
        finally:
            conn.close()

    def _stats(self) -> dict:
        conn = self._conn()
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt, COALESCE(SUM(size), 0) AS bytes FROM sticker"
            ).fetchone()
            return {"count": int(row["cnt"]), "bytes": int(row["bytes"])}
        finally:
            conn.close()

    def _mark_used(self, sha: str) -> None:
        conn = self._conn()
        try:
            with conn:
                conn.execute(
                    "UPDATE sticker SET used_count = used_count + 1,"
                    " last_used = ? WHERE hash = ?", (time.time(), sha),
                )
        finally:
            conn.close()

    async def add(self, data: bytes, ext: str, sender_id: str,
                  sender_name: str, umo: str) -> bool:
        if not self.ok:
            return False
        sha = hashlib.sha256(data).hexdigest()[:32]
        path = self.lib / f"{sha}.{ext}"
        try:
            if not path.exists():
                await asyncio.to_thread(path.write_bytes, data)
            return await asyncio.to_thread(
                self._add, sha, str(path), ext, len(data),
                sender_id, sender_name, umo,
            )
        except Exception:  # noqa: BLE001
            return False

    async def set_tags(self, sha: str, tags: str) -> bool:
        if not self.ok:
            return False
        try:
            return await asyncio.to_thread(self._set_tags, sha, tags)
        except Exception:  # noqa: BLE001
            return False

    async def by_tag(self, tag: str) -> list[dict]:
        if not self.ok:
            return []
        try:
            return await asyncio.to_thread(self._by_tag, tag)
        except Exception:  # noqa: BLE001
            return []

    async def all_for_tag(self, only_untagged: bool = True) -> list[dict]:
        if not self.ok:
            return []
        try:
            return await asyncio.to_thread(self._all_for_tag, only_untagged)
        except Exception:  # noqa: BLE001
            return []

    async def count(self) -> int:
        if not self.ok:
            return 0
        try:
            return await asyncio.to_thread(self._count)
        except Exception:  # noqa: BLE001
            return 0

    async def random_one(self) -> tuple[str, str] | None:
        if not self.ok:
            return None
        try:
            row = await asyncio.to_thread(self._random)
        except Exception:  # noqa: BLE001
            return None
        if not row:
            return None
        return row["hash"], row["path"]

    async def list_page(self, offset: int, limit: int) -> tuple[int, list[dict]]:
        if not self.ok:
            return 0, []
        try:
            return await asyncio.to_thread(self._list, offset, limit)
        except Exception:  # noqa: BLE001
            return 0, []

    async def delete(self, hashes: list[str]) -> int:
        if not self.ok or not hashes:
            return 0
        try:
            removed, paths = await asyncio.to_thread(self._delete, hashes)
        except Exception:  # noqa: BLE001
            return 0
        for path in paths:
            try:
                Path(path).unlink(missing_ok=True)
            except OSError:
                pass
        return removed

    async def stats(self) -> dict:
        if not self.ok:
            return {"count": 0, "bytes": 0}
        try:
            return await asyncio.to_thread(self._stats)
        except Exception:  # noqa: BLE001
            return {"count": 0, "bytes": 0}

    async def mark_used(self, sha: str) -> None:
        if not self.ok:
            return
        try:
            await asyncio.to_thread(self._mark_used, sha)
        except Exception:  # noqa: BLE001
            pass


def data_root(plugin_dir: str) -> Path:
    candidates = []
    try:
        from astrbot.api.star import StarTools

        candidates.append(Path(StarTools.get_data_dir(plugin_dir)))
    except Exception:  # noqa: BLE001
        pass
    try:
        from astrbot.core.utils.astrbot_path import get_astrbot_data_path

        candidates.append(Path(get_astrbot_data_path()) / "plugin_data" / plugin_dir)
    except Exception:  # noqa: BLE001
        pass
    candidates.append(Path.cwd() / "data" / "plugin_data" / plugin_dir)
    for path in candidates:
        try:
            path.mkdir(parents=True, exist_ok=True)
            return path
        except OSError:
            continue
    return Path.cwd()


class Sticker(Star):
    def __init__(self, context: Context, config: dict | None = None) -> None:
        super().__init__(context)
        self.cfg = Config(config)
        self.store = Store(data_root(PLUGIN_DIR))
        self._last_send: dict[str, float] = {}
        self._last_sent: dict[str, str] = {}
        self._rng = random.random
        self._clock = time.monotonic
        self._autotag: dict = {"running": False, "done": 0, "total": 0,
                               "ok": 0, "fail": 0, "started": 0.0,
                               "error": ""}
        self._log = getattr(self, "logger", None) or _api_logger
        if context is not None and hasattr(context, "register_web_api"):
            for route, handler, methods, desc in (
                (f"/{PLUGIN_DIR}/list", self.api_list, ["GET"], "表情包列表"),
                (f"/{PLUGIN_DIR}/delete", self.api_delete, ["POST"], "删除表情包"),
                (f"/{PLUGIN_DIR}/stats", self.api_stats, ["GET"], "表情包统计"),
                (f"/{PLUGIN_DIR}/tag", self.api_tag, ["POST"], "给表情打标签"),
                (f"/{PLUGIN_DIR}/autotag", self.api_autotag, ["POST"], "自动打标签"),
                (f"/{PLUGIN_DIR}/autotag/status", self.api_autotag_status,
                 ["GET"], "打标签进度"),
            ):
                try:
                    context.register_web_api(route, handler, methods, desc)
                except Exception as exc:  # noqa: BLE001
                    self._log.warning("sticker 注册接口失败 %s：%s", route, exc)

    async def initialize(self) -> None:
        self._log.info(
            "sticker 已加载 | 收集=%s 概率=%.2f 冷却=%.0fs 会话=%s",
            self.cfg.collect, self.cfg.probability, self.cfg.cooldown,
            self.cfg.whitelist,
        )
        if self.store.ok:
            self._log.info("sticker 库：%s（已有 %d 张）",
                           self.store.lib, await self.store.count())
        else:
            self._log.error("sticker 库不可用，只读功能失效。")

    # ------------------------------------------------------------------ 收集
    @filter.event_message_type(filter.EventMessageType.ALL, priority=200)
    async def collect_images(self, event: AstrMessageEvent):
        """priority 200：比 reply_gate 先跑，收完图就放行，不拦事件。"""
        if not self.cfg.enabled or not self.cfg.collect:
            return
        umo = event.unified_msg_origin
        if not self._in_scope(umo):
            return
        sender_id = str(event.get_sender_id() or "")
        self_id = str(getattr(event, "get_self_id", lambda: "")() or "")
        # 只收集别人发的，不收机器人自己发出的消息
        if self_id and sender_id and sender_id == self_id:
            return
        comps = self._image_comps(event)
        if not comps:
            return
        sender_name = (event.get_sender_name() or "").strip() or sender_id
        for comp in comps[:3]:
            data = await self._read_image(comp)
            if not data:
                continue
            ext = self._sniff(data)
            if not ext:
                continue
            if self.cfg.store_emoji_only and not self._is_sticker(event, comp, data, ext):
                self._log.info("sticker 跳过普通图片 %d KB（%s）", len(data) // 1024, ext)
                continue
            added = await self.store.add(data, ext, sender_id, sender_name, umo)
            self._log.info("sticker %s %d KB（%s）",
                           "收下" if added else "重复跳过",
                           len(data) // 1024, ext)

    # ------------------------------------------------------------------ 发送
    @filter.on_decorating_result()
    async def maybe_attach(self, event: AstrMessageEvent):
        """回复发送前，按概率往消息链里追加一张表情包。"""
        if not self.cfg.enabled or Comp is None:
            return
        umo = event.unified_msg_origin
        if not self._in_scope(umo):
            return
        result = event.get_result()
        if result is None or not getattr(result, "chain", None):
            return
        if not self.cfg.with_text and len(result.chain) > 1:
            return
        if self._rng() >= self.cfg.probability:
            return
        if self._cooling(umo):
            return
        picked = await self.store.random_one()
        if not picked:
            return
        sha, path = picked
        if self.cfg.avoid_repeat and self._last_sent.get(umo) == sha:
            again = await self.store.random_one()
            if again:
                sha, path = again
        if not Path(path).is_file():
            return
        try:
            result.chain.append(self._sticker_comp(path))
        except Exception as exc:  # noqa: BLE001
            self._log.warning("sticker 追加失败：%s", exc)
            return
        self._last_send[umo] = self._clock()
        self._last_sent[umo] = sha
        await self.store.mark_used(sha)
        self._log.info("sticker 附了一张：%s", Path(path).name)

    # ------------------------------------------------------------------ 指令
    @filter.command("表情")
    async def cmd_sticker(self, event: AstrMessageEvent, sub: str = ""):
        """发一张表情包 / 看统计"""
        sub = (sub or "").strip()
        if sub in ("数量", "count", "统计"):
            total = await self.store.count()
            yield event.plain_result(f"表情包库：{total} 张")
            return
        if sub in ("打标签", "autotag", "自动标签"):
            if str(event.get_sender_id() or "") not in self.cfg.admins:
                yield event.plain_result("只有管理员能打标签。")
                return
            started, total = await self._start_autotag(False)
            if started:
                yield event.plain_result(
                    f"开始给 {total} 张表情打标签，跑完看日志。")
            elif total:
                yield event.plain_result(
                    f"正在打标签（{self._autotag.get('done')}/{total}）。")
            else:
                yield event.plain_result("没有需要打标签的表情。")
            return
        picked = await self.store.random_one()
        if not picked:
            yield event.plain_result("还没收到表情包。")
            return
        sha, path = picked
        if not Path(path).is_file():
            yield event.plain_result("库里的文件不见了。")
            return
        await self.store.mark_used(sha)
        if self._is_gif_file(path) and Comp is not None and hasattr(Comp, "File") and hasattr(event, "chain_result"):
            yield event.chain_result([self._sticker_comp(path)])
            return
        yield event.image_result(path)

    # ------------------------------------------------------------------ 管理页接口
    async def api_list(self):
        if request is None:
            return {"items": [], "total": 0}
        offset = max(0, request.query.get("offset", 0, type=int) or 0)
        limit = min(60, max(1, request.query.get("limit", 12, type=int) or 12))
        total, rows = await self.store.list_page(offset, limit)
        items = []
        for row in rows:
            path = Path(row["path"])
            try:
                if not path.is_file():
                    continue
                raw = await asyncio.to_thread(path.read_bytes)
            except OSError:
                continue
            ext = (row.get("ext") or path.suffix.lstrip(".")).lower()
            mime = "image/jpeg" if ext in ("jpg", "jpeg") else f"image/{ext}"
            items.append({
                "hash": row["hash"],
                "size": row["size"],
                "sender": row.get("sender_name") or "",
                "created_at": int(row.get("created_at") or 0),
                "used": int(row.get("used_count") or 0),
                "tags": row.get("tags") or "",
                "data_url": f"data:{mime};base64,"
                            f"{base64.b64encode(raw).decode()}",
            })
        return json_response({"total": total, "items": items})

    async def api_delete(self):
        if request is None:
            return {"deleted": 0}
        payload = await request.json(default={})
        hashes = payload.get("hashes") or []
        if not isinstance(hashes, list):
            return error_response("hashes 必须是数组", status_code=400)
        clean = [str(h) for h in hashes if isinstance(h, str) and len(h) == 32]
        removed = await self.store.delete(clean)
        self._log.info("sticker 删除 %d 张", removed)
        return json_response({"deleted": removed})

    async def api_tag(self):
        if request is None:
            return {"saved": False}
        payload = await request.json(default={})
        sha = str(payload.get("hash") or "").strip()
        tags = str(payload.get("tags") or "").strip()[:80]
        if len(sha) != 32:
            return error_response("hash 不合法", status_code=400)
        ok = await self.store.set_tags(sha, tags)
        return json_response({"saved": bool(ok), "hash": sha, "tags": tags})

    async def api_stats(self):
        data = await self.store.stats()
        return json_response({
            "count": data["count"],
            "size_mb": round(data["bytes"] / 1024 / 1024, 2),
        })

    # ------------------------------------------------------------------ 自动打标签
    async def _provider(self):
        umo = next((u for u in self.cfg.whitelist
                    if u and u != "*" and not u.endswith("*")), None)
        try:
            getter = getattr(self.context, "get_using_provider_async", None)
            if getter is not None:
                return await getter(umo)
            return self.context.get_using_provider(umo)  # 老版本兜底
        except Exception as exc:  # noqa: BLE001
            self._log.warning("sticker 取模型失败：%s", exc)
            return None

    @staticmethod
    def _text_of(resp) -> str:
        for attr in ("completion_text", "text"):
            value = getattr(resp, attr, None)
            if isinstance(value, str) and value.strip():
                return value
        chain = getattr(resp, "result_chain", None)
        if chain is not None and hasattr(chain, "get_plain_text"):
            try:
                return chain.get_plain_text()
            except Exception:  # noqa: BLE001
                pass
        return ""

    async def _tag_one(self, provider, path: Path) -> str:
        try:
            resp = await asyncio.wait_for(
                provider.text_chat(prompt=_AUTOTAG_PROMPT,
                                   image_urls=[str(path)]),
                timeout=40,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            self._log.info("sticker 打标签失败 %s：%s", path.name, exc)
            return ""
        return _clean_tag(self._text_of(resp))

    async def _start_autotag(self, force: bool = False) -> tuple[bool, int]:
        if self._autotag.get("running"):
            return False, int(self._autotag.get("total") or 0)
        rows = await self.store.all_for_tag(only_untagged=not force)
        if not rows:
            return False, 0
        self._autotag = {"running": True, "done": 0, "total": len(rows),
                         "ok": 0, "fail": 0, "started": time.time(),
                         "error": ""}
        asyncio.create_task(self._autotag_run(rows))
        return True, len(rows)

    async def _autotag_run(self, rows: list[dict]) -> None:
        provider = await self._provider()
        if provider is None:
            self._autotag.update({"running": False,
                                  "error": "没有可用的对话模型"})
            self._log.warning("sticker 自动标签：没有可用的对话模型")
            return
        sem = asyncio.Semaphore(3)

        async def one(row: dict) -> None:
            path = Path(row["path"])
            tag = ""
            async with sem:
                if path.is_file():
                    tag = await self._tag_one(provider, path)
            if tag and await self.store.set_tags(row["hash"], tag):
                self._autotag["ok"] += 1
            else:
                self._autotag["fail"] += 1
            self._autotag["done"] += 1

        try:
            await asyncio.gather(*(one(row) for row in rows))
            self._log.info("sticker 自动标签完成：%d/%d 成功",
                           self._autotag["ok"], self._autotag["total"])
        except asyncio.CancelledError:
            self._autotag["error"] = "已取消"
            raise
        except Exception as exc:  # noqa: BLE001
            self._autotag["error"] = str(exc)[:120]
            self._log.warning("sticker 自动标签中断：%s", exc)
        finally:
            self._autotag["running"] = False

    async def api_autotag(self):
        if request is None:
            return {"started": False}
        payload = await request.json(default={})
        started, total = await self._start_autotag(bool(payload.get("force")))
        if started:
            self._log.info("sticker 开始自动打标签：%d 张", total)
        return json_response({"started": started, "total": total,
                              "status": self._autotag})

    async def api_autotag_status(self):
        return json_response(self._autotag)

    # ------------------------------------------------------------------ 工具
    def _cooling(self, umo: str) -> bool:
        if self.cfg.cooldown <= 0:
            return False
        return (self._clock() - self._last_send.get(umo, 0.0)) < self.cfg.cooldown

    def _in_scope(self, umo: str) -> bool:
        for pattern in self.cfg.whitelist:
            if pattern == "*" or pattern == umo:
                return True
            if pattern.endswith("*") and umo.startswith(pattern[:-1]):
                return True
        return False

    @staticmethod
    def _is_gif_file(path: str | Path) -> bool:
        p = Path(path)
        if p.suffix.lower() == ".gif":
            return True
        try:
            with p.open("rb") as fh:
                return fh.read(4) == b"GIF8"
        except OSError:
            return False

    @classmethod
    def _sticker_comp(cls, path: str | Path):
        """构造发送组件：GIF 用 Comp.File 走文件剪贴板保留动图，静态图用 Comp.Image。"""
        p = Path(path).resolve()
        if cls._is_gif_file(p) and Comp is not None and hasattr(Comp, "File"):
            return Comp.File(name=p.name, file=str(p))
        return Comp.Image.fromFileSystem(str(p))

    def _raw_text(self, event: AstrMessageEvent) -> str:
        obj = getattr(event, "message_obj", None)
        parts: list[str] = []
        raw = getattr(obj, "message_str", "") if obj is not None else ""
        if raw:
            parts.append(str(raw))
        msg_str = getattr(event, "message_str", "") or ""
        if msg_str and msg_str not in parts:
            parts.append(str(msg_str))
        try:
            for c in event.get_messages() or []:
                if type(c).__name__ == "Plain":
                    t = getattr(c, "text", "") or ""
                    if t:
                        parts.append(str(t))
        except Exception:  # noqa: BLE001
            pass
        return " ".join(parts)

    def _is_sticker(self, event: AstrMessageEvent, comp, data: bytes, ext: str) -> bool:
        """严格判断这是微信/QQ 表情包还是普通图片。

        不再按文件体积（<=120KB）或纯后缀猜测，避免误收普通照片和截图：
        1. 原始文本 / Plain 段 / summary 含 [表情] 或 [动画表情] 标记（AstrWeChat 表情固定带 [表情]）；
        2. OneBot v11 组件带明确表情属性（subType/sub_type == 1、is_emoji、emoji、mface）；
        3. 组件类型为 emoji / sticker / mface / face。
        """
        text = self._raw_text(event)
        if "[表情]" in text or "[动画表情]" in text:
            return True
        summary = str(getattr(comp, "summary", "") or "")
        if "[表情]" in summary or "[动画表情]" in summary:
            return True
        for attr in ("is_emoji", "emoji", "mface"):
            if getattr(comp, attr, None):
                return True
        for attr in ("subType", "sub_type"):
            val = getattr(comp, attr, None)
            if str(val) == "1" or val == 1:
                return True
        kind = str(getattr(comp, "type", "") or "").lower()
        if kind in ("emoji", "sticker", "mface", "face"):
            return True
        return False

    @staticmethod
    def _image_comps(event: AstrMessageEvent) -> list:
        try:
            comps = event.get_messages() or []
        except Exception:  # noqa: BLE001
            return []
        return [c for c in comps if type(c).__name__ == "Image"]

    def _sniff(self, data: bytes) -> str | None:
        for magic, ext in _MAGIC:
            if data.startswith(magic):
                return ext
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return "webp"
        return None

    async def _read_image(self, comp) -> bytes | None:
        """本地文件优先，其次 base64://，最后 http(s) 下载。"""
        for attr in ("file", "path"):
            value = getattr(comp, attr, None)
            if isinstance(value, str) and value.strip() and Path(value.strip()).is_file():
                try:
                    data = Path(value.strip()).read_bytes()
                except OSError:
                    continue
                return data if 0 < len(data) <= self.cfg.max_bytes else None
        for attr in ("url", "file", "path"):
            value = getattr(comp, attr, None)
            if not isinstance(value, str) or not value.strip():
                continue
            value = value.strip()
            if value.startswith("base64://"):
                try:
                    return base64.b64decode(value[len("base64://"):])
                except Exception:  # noqa: BLE001
                    return None
            if value.startswith(("http://", "https://")):
                return await self._download(value)
        return None

    async def _download(self, url: str) -> bytes | None:
        try:
            import aiohttp

            timeout = aiohttp.ClientTimeout(total=15)
            async with aiohttp.ClientSession(timeout=timeout,
                                             trust_env=False) as sess:
                async with sess.get(url) as resp:
                    if resp.status != 200:
                        return None
                    data = await resp.read()
                    return data if 0 < len(data) <= self.cfg.max_bytes else None
        except Exception as exc:  # noqa: BLE001
            self._log.debug("sticker 下载失败：%s", exc)
            return None
