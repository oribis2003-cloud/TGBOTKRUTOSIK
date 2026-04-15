const params = new URLSearchParams(window.location.search);
const uid = params.get("uid");
const token = params.get("token");
const grid = document.getElementById("settings-grid");
const statusEl = document.getElementById("status");
const saveBtn = document.getElementById("save-btn");
let options = {};
let settings = {};

const fields = [
  ["mode", "Режим", "select"],
  ["ordinary_text_model", "Модель текста (обычный)", "select"],
  ["rp_text_model", "Модель текста (RP)", "select"],
  ["image_model", "Модель фото", "select"],
  ["voice_model", "Голос", "select"],
  ["music_model", "Музыка", "select"],
  ["web_access_mode", "Интернет", "select"],
  ["rp_realism", "Реализм RP", "select"],
  ["rp_style", "Стиль RP", "select"],
  ["tts_enabled", "Авто-озвучка", "checkbox"],
  ["rp_scenario", "Текущий сеттинг RP", "textarea"],
];

async function loadData() {
  const [optsRes, settingsRes] = await Promise.all([
    fetch("/api/options"),
    fetch(`/api/settings?uid=${encodeURIComponent(uid)}&token=${encodeURIComponent(token)}`),
  ]);
  options = await optsRes.json();
  settings = await settingsRes.json();
  render();
}

function render() {
  grid.innerHTML = "";
  for (const [key, label, type] of fields) {
    const wrap = document.createElement("div");
    wrap.className = "field";

    const title = document.createElement("label");
    title.textContent = label;
    wrap.appendChild(title);

    let control;
    if (type === "select") {
      control = document.createElement("select");
      const source = options[key] || (key === "mode" ? ["ordinary", "rp"] : []);
      for (const item of source) {
        const opt = document.createElement("option");
        opt.value = item;
        opt.textContent = item;
        if (settings[key] === item) opt.selected = true;
        control.appendChild(opt);
      }
    } else if (type === "checkbox") {
      control = document.createElement("input");
      control.type = "checkbox";
      control.checked = Boolean(settings[key]);
    } else if (type === "textarea") {
      control = document.createElement("textarea");
      control.value = settings[key] || "";
    } else {
      control = document.createElement("input");
      control.value = settings[key] || "";
    }
    control.dataset.key = key;
    wrap.appendChild(control);
    grid.appendChild(wrap);
  }
}

saveBtn.addEventListener("click", async () => {
  const payload = {};
  grid.querySelectorAll("[data-key]").forEach((el) => {
    const key = el.dataset.key;
    if (el.type === "checkbox") payload[key] = el.checked;
    else payload[key] = el.value;
  });

  statusEl.textContent = "Сохраняю...";
  const res = await fetch(`/api/settings?uid=${encodeURIComponent(uid)}&token=${encodeURIComponent(token)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (res.ok) {
    statusEl.textContent = "Сохранено";
  } else {
    let message = "Ошибка сохранения";
    try {
      const data = await res.json();
      if (data?.error === "invalid_settings" && Array.isArray(data.fields)) {
        message = `Неверные значения: ${data.fields.join(", ")}`;
      }
    } catch (_) {
      // ignore malformed error body and keep generic message
    }
    statusEl.textContent = message;
  }
  if (window.Telegram?.WebApp) {
    window.Telegram.WebApp.HapticFeedback.notificationOccurred(res.ok ? "success" : "error");
  }
});

if (window.Telegram?.WebApp) {
  window.Telegram.WebApp.ready();
  window.Telegram.WebApp.expand();
}

loadData().catch((error) => {
  statusEl.textContent = "Не удалось загрузить настройки";
  console.error(error);
});
