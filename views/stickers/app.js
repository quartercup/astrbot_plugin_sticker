// 表情包库管理页：列表 / 翻页 / 删除
const bridge = window.AstrBotPluginView;
const $ = (id) => document.getElementById(id);

const state = { offset: 0, limit: 12, total: 0, items: [] };

function toast(message) {
  const el = $("toast");
  if (!el) return;
  el.textContent = message;
  el.classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => el.classList.remove("show"), 1800);
}

window.addEventListener("error", (ev) => {
  toast("页面脚本出错：" + (ev.message || "unknown"));
});

function fmtSize(bytes) {
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(0) + " KB";
  return (bytes / 1024 / 1024).toFixed(1) + " MB";
}

function render() {
  const grid = $("grid");
  grid.innerHTML = "";
  $("empty").hidden = state.items.length > 0;

  for (const item of state.items) {
    const card = document.createElement("div");
    card.className = "card";

    const img = document.createElement("img");
    img.src = item.data_url;
    img.loading = "lazy";
    img.alt = item.hash;

    const info = document.createElement("div");
    info.className = "info";
    const who = document.createElement("span");
    who.textContent = item.sender || "未知";
    who.title = item.sender || "";

    // 行内编辑：不用 prompt()，插件页在沙箱 iframe 里会被浏览器静默拦掉
    const editor = document.createElement("div");
    editor.className = "editor";
    editor.hidden = true;
    const input = document.createElement("input");
    input.type = "text";
    input.placeholder = "标签，顿号/逗号分隔";
    input.value = item.tags || "";
    input.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") saveTags(item.hash, input.value);
    });
    const save = document.createElement("button");
    save.textContent = "保存";
    save.addEventListener("click", () => saveTags(item.hash, input.value));
    editor.append(input, save);

    const tagBtn = document.createElement("button");
    tagBtn.className = "ghost";
    tagBtn.textContent = item.tags ? "标签:" + item.tags : "标签";
    tagBtn.style.fontSize = "12px";
    tagBtn.addEventListener("click", () => {
      editor.hidden = !editor.hidden;
      if (!editor.hidden) input.focus();
    });

    const detail = document.createElement("span");
    detail.textContent = `${fmtSize(item.size)} · 用过 ${item.used} 次`;
    info.append(tagBtn, who, detail);

    // 两次点击确认，不用 confirm()
    const del = document.createElement("button");
    del.className = "del";
    del.textContent = "删除";
    let armed = false;
    del.addEventListener("click", () => {
      if (!armed) {
        armed = true;
        del.textContent = "确认删除";
        setTimeout(() => {
          armed = false;
          del.textContent = "删除";
        }, 3000);
        return;
      }
      removeOne(item.hash);
    });

    card.append(img, info, editor, del);
    grid.append(card);
  }

  $("page").textContent =
    `第 ${Math.floor(state.offset / state.limit) + 1} 页 · 共 ${state.total} 张`;
  $("prev").disabled = state.offset <= 0;
  $("next").disabled = state.offset + state.limit >= state.total;
}

async function load() {
  try {
    const [list, stats] = await Promise.all([
      bridge.apiGet("list", { offset: state.offset, limit: state.limit }),
      bridge.apiGet("stats"),
    ]);
    state.total = list.total || 0;
    state.items = list.items || [];
    if (stats) {
      $("stats").textContent = `${stats.count} 张 · ${stats.size_mb} MB`;
    }
    render();
  } catch (error) {
    toast("加载失败：" + (error.message || error));
  }
}

async function saveTags(hash, tags) {
  try {
    await bridge.apiPost("tag", { hash: hash, tags: String(tags || "").trim() });
    toast("标签已保存");
    await load();
  } catch (error) {
    toast("保存失败：" + (error.message || error));
  }
}

async function removeOne(hash) {
  try {
    const result = await bridge.apiPost("delete", { hashes: [hash] });
    toast(`已删除 ${result.deleted ?? 0} 张`);
    if (state.items.length === 1 && state.offset > 0) {
      state.offset = Math.max(0, state.offset - state.limit);
    }
    await load();
  } catch (error) {
    toast("删除失败：" + (error.message || error));
  }
}

let tagTimer = null;

function showTagStatus(s) {
  const el = $("autotagInfo");
  if (!el) return;
  el.textContent = s && s.total
    ? `标签 ${s.done}/${s.total}（成功 ${s.ok}${s.fail ? "，失败 " + s.fail : ""}）`
    : "";
}

async function pollAutotag() {
  try {
    const s = await bridge.apiGet("autotag/status");
    showTagStatus(s);
    if (!s.running) {
      if (tagTimer) { clearInterval(tagTimer); tagTimer = null; await load(); }
      return;
    }
    if (!tagTimer) tagTimer = setInterval(pollAutotag, 2000);
  } catch (error) { /* 忽略 */ }
}

async function startAutotag() {
  try {
    const r = await bridge.apiPost("autotag", { force: false });
    if (r.started) toast(`开始给 ${r.total} 张打标签`);
    else if (r.total) toast("已经在打了");
    else toast("没有需要打标签的表情");
    pollAutotag();
  } catch (error) {
    toast("启动失败：" + (error.message || error));
  }
}

$("autotag").addEventListener("click", startAutotag);
$("refresh").addEventListener("click", load);
$("prev").addEventListener("click", () => {
  state.offset = Math.max(0, state.offset - state.limit);
  load();
});
$("next").addEventListener("click", () => {
  state.offset += state.limit;
  load();
});

await bridge.ready();
load();
pollAutotag();
