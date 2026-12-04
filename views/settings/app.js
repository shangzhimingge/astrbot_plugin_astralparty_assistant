const bridge = window.AstrBotPluginView || window.AstrBotPluginPage;
const form = document.querySelector("#settings-form");
const fields = document.querySelector("#fields");
const keyInput = document.querySelector("#api-key");
const keyHint = document.querySelector("#key-hint");
const clearKey = document.querySelector("#clear-key");
const apiStatus = document.querySelector("#api-status");
const feedback = document.querySelector("#feedback");
const saveButton = document.querySelector("#save");
const reloadButton = document.querySelector("#reload");
const inputs = Array.from(fields.querySelectorAll("input")).filter((input) => input !== keyInput);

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
    const value = input.type === "checkbox" ? input.checked
      : input.type === "number" ? input.valueAsNumber
      : input.value.trim();
    if (value !== savedConfig?.[input.name]) patch[input.name] = value;
  }
  if (keyInput.value.trim()) patch.api_key = keyInput.value.trim();
  else if (clearPending) patch.api_key = "";
  return patch;
}

function renderControls() {
  fields.disabled = busy || savedConfig === null;
  const dirty = savedConfig && Object.keys(changes()).length;
  saveButton.disabled = fields.disabled || !dirty;
  reloadButton.disabled = busy;
  reloadButton.textContent = dirty ? "撤销修改" : "刷新";
  clearKey.hidden = !keyConfigured;
  clearKey.textContent = clearPending ? "撤销清除" : "清除";
  keyHint.textContent = clearPending ? "保存后将清除 API Key。"
    : keyConfigured ? "留空保留已保存的 Key，填写新值可替换。"
    : "填写 API 文档中 Bearer 后的值。";
}

function renderSettings(data) {
  savedConfig = data.config;
  keyConfigured = data.api_key_configured;
  clearPending = false;
  for (const input of inputs) {
    if (input.type === "checkbox") input.checked = savedConfig[input.name];
    else input.value = savedConfig[input.name];
  }
  keyInput.value = "";
  keyInput.placeholder = keyConfigured ? "••••••••" : "输入 API Key";
  apiStatus.dataset.configured = keyConfigured;
  apiStatus.textContent = keyConfigured ? "API Key 已配置" : "API Key 未配置";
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
  const patch = changes();
  if (!Object.keys(patch).length) return;
  busy = true;
  renderControls();
  showMessage("正在保存…");
  try {
    renderSettings(await bridge.apiPost("settings", patch));
    showMessage("设置已保存并生效。");
  } catch (error) {
    showMessage(error.message || "保存失败，请重试。", true);
  } finally {
    busy = false;
    renderControls();
  }
});

window.addEventListener("focus", () => {
  if (!busy && savedConfig && !Object.keys(changes()).length) loadSettings();
});

loadSettings();
