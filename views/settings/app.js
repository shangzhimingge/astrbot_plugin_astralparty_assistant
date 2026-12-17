const bridge = window.AstrBotPluginView || window.AstrBotPluginPage;
const form = document.querySelector("#settings-form");
const fields = document.querySelector("#fields");
const urlInput = document.querySelector("#api-base-url");
const keyInput = document.querySelector("#api-key");
const keyHint = document.querySelector("#key-hint");
const clearKey = document.querySelector("#clear-key");
const apiStatus = document.querySelector("#api-status");
const feedback = document.querySelector("#feedback");
const saveButton = document.querySelector("#save");
const reloadButton = document.querySelector("#reload");
const inputs = Array.from(fields.querySelectorAll("input")).filter((input) => input !== keyInput);

const $ = (id) => document.getElementById(id);
let heroes = [], positions = {}, manual = new Map(), original = "";
let ticket = "", expiryTimer, uid;
let savedConfig = null;
let keyConfigured = false;
let clearPending = false;
let busy = false;

function showMessage(message, error = false) {
  feedback.textContent = message;
  feedback.dataset.error = error;
}

function changes() {
  const patch = {};
  for (const input of inputs) {
    if (input.name === "command_aliases") {
      const aliases = [...new Set(input.value.split(/[\s,，、]+/u).filter(Boolean))];
      if (JSON.stringify(aliases) !== JSON.stringify(savedConfig?.command_aliases ?? [])) {
        patch.command_aliases = aliases;
      }
      continue;
    }
    const value = input.type === "checkbox" ? input.checked
      : input.type === "number" ? input.valueAsNumber
      : input.value.trim();
    if (value !== savedConfig?.[input.name]) patch[input.name] = value;
  }
  if (keyInput.value.trim()) patch.api_key = keyInput.value.trim();
  else if (clearPending) patch.api_key = "";
  if (JSON.stringify([...manual]) !== original) {
    patch.role_overrides = [...manual].map(([id, role]) => id + ":" + role);
  }
  return patch;
}

function serviceReady() {
  return keyConfigured && Boolean(savedConfig?.api_base_url?.trim());
}

function renderControls() {
  fields.disabled = busy || savedConfig === null;
  const dirty = savedConfig && Object.keys(changes()).length;
  saveButton.disabled = fields.disabled || !dirty;
  $("sync").disabled = fields.disabled || !!dirty || !!ticket;
  $("login").disabled = fields.disabled || !!ticket || !!dirty || !serviceReady();
  $("confirm").disabled = $("cancel").disabled = busy;
  for (const select of $("roster").querySelectorAll("select")) select.disabled = busy;
  if (dirty && feedback.dataset.error !== "true" && !busy) showMessage("有未保存的修改，请先保存或撤销。");
  if (!dirty && feedback.textContent === "有未保存的修改，请先保存或撤销。") showMessage("");
  saveButton.textContent = dirty ? "保存修改" : "保存设置";
  reloadButton.disabled = busy || !!ticket;
  reloadButton.textContent = dirty ? "撤销修改" : "刷新";
  clearKey.hidden = !keyConfigured;
  clearKey.textContent = clearPending ? "撤销清除" : "清除";
  keyHint.textContent = clearPending ? "保存后将清除 API Key。"
    : keyConfigured && urlInput.value.trim() && urlInput.value.trim() !== savedConfig?.api_base_url && !keyInput.value.trim()
    ? "保存后将使用已有 Key 请求新地址，请核对服务地址。"
    : keyConfigured ? "留空保留已保存的 Key，填写新值可替换。"
    : "填写 API 文档中 Bearer 后的值。";
}

function renderSettings(data) {
  savedConfig = data.config;
  heroes = data.heroes;
  positions = data.positions;
  uid = data.bot_uid;
  manual = new Map((savedConfig.role_overrides || []).filter(v => typeof v === "string").map(v => v.split(":")));
  original = JSON.stringify([...manual]);
  const date = new Date(data.synced_at);
  $("summary").textContent = "图鉴更新于 " + date.toLocaleString("zh-CN", {hour12:false, dateStyle:"medium",timeStyle:"short"});
  renderRoster();
  keyConfigured = data.api_key_configured;
  showAccount();
  clearPending = false;
  for (const input of inputs) {
    if (input.name === "command_aliases") input.value = (savedConfig.command_aliases ?? []).join("、");
    else if (input.type === "checkbox") input.checked = savedConfig[input.name];
    else input.value = savedConfig[input.name];
  }
  keyInput.value = "";
  keyInput.placeholder = keyConfigured ? "••••••••" : "输入 API Key";
  apiStatus.dataset.configured = serviceReady();
  apiStatus.textContent = !savedConfig.api_base_url?.trim() ? "服务地址未配置"
    : keyConfigured ? "查询服务已配置" : "API Key 未配置";
}

async function loadSettings() {
  if (!bridge) {
    showMessage("请从 AstrBot 插件详情打开星趴设置。", true);
    apiStatus.textContent = "无法读取配置";
    return;
  }
  busy = true;
  renderControls();
  showMessage("正在读取插件配置…");
  try {
    await bridge.ready();
    renderSettings(await bridge.apiGet("settings"));
    showMessage("");
  } catch (error) {
    showMessage(error.message || "读取设置失败，请重试。", true);
    if (!savedConfig) apiStatus.textContent = "无法读取配置";
  } finally {
    busy = false;
    renderControls();
  }
}

reloadButton.addEventListener("click", loadSettings);

clearKey.addEventListener("click", () => {
  keyInput.value = "";
  clearPending = !clearPending;
  renderControls();
});

form.addEventListener("input", (event) => {
  if (event.target === keyInput && keyInput.value.trim()) clearPending = false;
  showMessage("");
  renderControls();
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (busy || !savedConfig) return;
  if (!form.checkValidity()) {
    visit("options");
    form.reportValidity();
    return;
  }
  const patch = changes();
  if (!Object.keys(patch).length) return;
  busy = true;
  renderControls();
  showMessage("正在保存…");
  try {
    renderSettings(await bridge.apiPost("settings", patch));
    if ("api_key" in patch || "api_base_url" in patch) hideQR();
    showMessage("设置已保存并生效。");
  } catch (error) {
    showMessage(error.message || "保存失败，请重试。", true);
  } finally {
    busy = false;
    renderControls();
  }
});

window.addEventListener("focus", () => {
  if (!busy && !ticket && savedConfig && !Object.keys(changes()).length) loadSettings();
});

function visit(page) {
  $("roles").hidden = page !== "roles";
  $("account").hidden = page !== "account";
  fields.hidden = page !== "options";
  for (const tab of document.querySelectorAll("nav button")) {
    tab.setAttribute("aria-pressed", tab.dataset.page === page);
  }
}

document.querySelectorAll("nav button").forEach(tab => {
  tab.onclick = () => visit(tab.dataset.page);
});
$("go-key").onclick = () => { visit("options"); (urlInput.value.trim() ? keyInput : urlInput).focus(); };

function element(tag, text, cls = "") {
  const el = document.createElement(tag);
  el.className = cls;
  el.textContent = text;
  return el;
}

function renderRoster() {
  const list = $("roster");
  const filter = $("filter");
  const query = $("search").value.trim().toLowerCase();
  const labels = {...positions, any: "仅自由位"};
  if (filter.options.length === 3) {
    for (const [code, label] of Object.entries(labels)) filter.add(new Option(label, code));
  }
  const current = h => manual.get(h.id) || h.base;
  const missing = heroes.filter(h => !current(h)).length;
  const assigned = heroes.filter(h => manual.has(h.id)).length;
  $("total").textContent = heroes.length;
  $("missing").textContent = missing;
  $("assigned").textContent = assigned;
  document.querySelectorAll("[data-filter]").forEach(button =>
    button.setAttribute("aria-pressed", button.dataset.filter === filter.value));
  const active = document.activeElement?.dataset?.hero;
  list.replaceChildren();
  const ordered = [...heroes].sort((a, b) => Number(!!a.base) - Number(!!b.base));
  for (const hero of ordered) {
    const code = current(hero);
    const match = filter.value;
    if (match && !(match === "manual" ? manual.has(hero.id) :
        match === "unassigned" ? !code : code === match)) continue;
    if (![hero.name, hero.id, hero.title].join(" ").toLowerCase().includes(query)) continue;
    const row = element("div", "", "person");
    const pic = element("span", hero.name.slice(0, 1), "portrait");
    pic.setAttribute("aria-hidden", "true");
    if (hero.avatar) {
      const img = new Image();
      img.src = hero.avatar;
      img.alt = "";
      pic.replaceChildren(img);
    }
    const intro = element("div", "", "intro");
    intro.append(element("strong", hero.name), element("small", "#" + hero.id + " · " + hero.title));
    const source = element("span", manual.has(hero.id) ? "手动" : code ? "图鉴" : "待分类", "source");
    source.dataset.kind = manual.has(hero.id) ? "manual" : code ? "auto" : "unknown";
    const select = document.createElement("select");
    select.dataset.hero = hero.id;
    select.setAttribute("aria-label", hero.name + "的定位");
    select.add(new Option("自动 · " + (labels[hero.base] || "未分类"), ""));
    for (const [key, label] of Object.entries(labels)) select.add(new Option(label, key));
    select.value = manual.get(hero.id) || "";
    select.disabled = busy;
    select.onchange = () => {
      if (select.value) manual.set(hero.id, select.value);
      else manual.delete(hero.id);
      showMessage("");
      renderRoster();
      renderControls();
    };
    row.dataset.role = code || "unknown";
    row.append(pic, intro, source, select);
    list.append(row);
    if (active === hero.id) select.focus({preventScroll: true});
  }
  $("empty").hidden = !!list.childElementCount;
  if (active && !list.contains(document.activeElement)) filter.focus({preventScroll: true});
}

document.querySelectorAll("[data-filter]").forEach(button => {
  button.onclick = () => { $("filter").value = button.dataset.filter; renderRoster(); };
});
$("reset").onclick = () => {
  $("search").value = $("filter").value = "";
  renderRoster();
  $("search").focus();
};
$("search").oninput = $("filter").onchange = renderRoster;
$("search").onkeydown = e => { if (e.key === "Enter") e.preventDefault(); };

function showAccount() {
  $("account-state").textContent = !serviceReady() ? "先在插件配置中保存服务地址和 API Key。" :
    uid ? "上次确认的账号 · UID " + uid : "尚未确认查询账号";
  $("go-key").hidden = serviceReady();
  $("login").textContent = uid ? "重新登录" : "扫码登录";
}

function hideQR() {
  clearInterval(expiryTimer);
  ticket = "";
  $("authorization").hidden = true;
  $("qr").removeAttribute("src");
}

async function control(action) {
  if (busy) return;
  busy = true;
  renderControls();
  showMessage(action === "refresh" ? "正在同步图鉴…" : "正在处理…");
  try {
    const data = await bridge.apiPost("control", {action, ticket});
    if (action === "start") {
      ticket = data.ticket;
      $("qr").src = data.qr;
      $("authorization").hidden = false;
      const until = Date.now() + data.ttl * 1000;
      function tick() {
        const left = Math.ceil((until - Date.now()) / 1000);
        if (left <= 0) {
          hideQR();
          showMessage("确认已超时，请重新获取二维码。", true);
          renderControls();
          return;
        }
        $("expiry").textContent = "确认剩余 " + Math.floor(left / 60) + ":" + String(left % 60).padStart(2, "0");
      }
      expiryTimer = setInterval(tick, 1000);
      tick();
      showMessage("请勿转发二维码。");
    } else if (action === "refresh") {
      renderSettings(await bridge.apiGet("settings"));
      showMessage(data.message, data.failed);
    } else {
      hideQR();
      if (action === "confirm") {
        uid = data.bot_uid;
        showAccount();
        showMessage("登录已确认 · " + data.name + "（UID " + uid + "）");
      } else showMessage("已取消本次确认。");
    }
  } catch (error) {
    showMessage(error.message || "操作失败，请稍后重试。", true);
  } finally {
    busy = false;
    renderControls();
  }
}

$("login").onclick = () => control("start");
$("confirm").onclick = () => control("confirm");
$("cancel").onclick = () => control("cancel");
$("sync").onclick = () => control("refresh");
window.addEventListener("pagehide", hideQR);
loadSettings();
