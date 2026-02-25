const API_BASE = "http://localhost:8000";

const chatEl = document.getElementById("chat");
const chatEmptyEl = document.getElementById("chat-empty");
const promptEl = document.getElementById("prompt");
const sendBtn = document.getElementById("send-btn");
const voiceBtn = document.getElementById("voice-btn");
const reindexBtn = document.getElementById("reindex-btn");
const clearBtn = document.getElementById("clear-btn");
const copyJsonBtn = document.getElementById("copy-json-btn");
const detailsTableEl = document.getElementById("details-table");
const detailsJsonEl = document.getElementById("details-json");
const selectedDevicesEl = document.getElementById("selected-devices");
const assumptionsEl = document.getElementById("assumptions");
const compatibilityEl = document.getElementById("compatibility");
const sourcesEl = document.getElementById("sources");
const reportLinkEl = document.getElementById("report-link");
const metricDevicesEl = document.getElementById("metric-devices");
const metricRowsEl = document.getElementById("metric-rows");
const metricBudgetEl = document.getElementById("metric-budget");
const statusPillEl = document.getElementById("status-pill");
const statusTextEl = document.getElementById("status-text");

let lastAssistantSummary = "";
let chatHistory = [];
const MAX_HISTORY_MESSAGES = 12;
let isSending = false;

if (window.marked) {
  window.marked.setOptions({
    gfm: true,
    breaks: true,
  });
}

const timeFormatter = new Intl.DateTimeFormat("ru-RU", {
  hour: "2-digit",
  minute: "2-digit",
});

function appendToHistory(role, content) {
  chatHistory.push({ role, content });
  if (chatHistory.length > MAX_HISTORY_MESSAGES) {
    chatHistory = chatHistory.slice(-MAX_HISTORY_MESSAGES);
  }
}

function setChatEmptyVisible() {
  const hasMessages = chatEl.querySelectorAll(".message").length > 0;
  if (chatEmptyEl) {
    chatEmptyEl.style.display = hasMessages ? "none" : "block";
  }
}

function renderBubbleContent(bubble, role, text) {
  if (!bubble) return;
  if (
    role === "assistant" &&
    typeof window.marked?.parse === "function" &&
    typeof window.DOMPurify?.sanitize === "function"
  ) {
    const markdownHtml = window.marked.parse(text || "");
    const safeHtml = window.DOMPurify.sanitize(markdownHtml);
    bubble.innerHTML = `<div class="md-content">${safeHtml}</div>`;
    return;
  }
  bubble.textContent = text || "";
}

function addMessage(role, text, options = {}) {
  const messageEl = document.createElement("div");
  messageEl.className = `message ${role}` + (options.pending ? " pending" : "");

  const bubble = document.createElement("div");
  bubble.className = "bubble";
  renderBubbleContent(bubble, role, text);

  const meta = document.createElement("div");
  meta.className = "meta";
  meta.textContent = options.metaText || timeFormatter.format(new Date());

  messageEl.appendChild(bubble);
  messageEl.appendChild(meta);
  chatEl.appendChild(messageEl);
  chatEl.scrollTop = chatEl.scrollHeight;

  if (!options.skipHistory) {
    appendToHistory(role, text);
  }

  setChatEmptyVisible();
  return messageEl;
}

function updateMessage(messageEl, text) {
  if (!messageEl) return;
  const bubble = messageEl.querySelector(".bubble");
  if (bubble) {
    const role = messageEl.classList.contains("assistant") ? "assistant" : "user";
    renderBubbleContent(bubble, role, text);
  }
  messageEl.classList.remove("pending");
}

function renderList(container, items, emptyText, formatter) {
  if (!container) return;
  container.innerHTML = "";
  if (!items || items.length === 0) {
    const empty = document.createElement("div");
    empty.className = "meta";
    empty.textContent = emptyText;
    container.appendChild(empty);
    return;
  }
  for (const item of items) {
    const row = document.createElement("div");
    row.className = "list-item";
    if (formatter) {
      const parts = formatter(item);
      for (const part of parts) {
        row.appendChild(part);
      }
    } else {
      row.textContent = String(item);
    }
    container.appendChild(row);
  }
}

function renderChips(container, items, emptyText) {
  if (!container) return;
  container.innerHTML = "";
  if (!items || items.length === 0) {
    const empty = document.createElement("div");
    empty.className = "meta";
    empty.textContent = emptyText;
    container.appendChild(empty);
    return;
  }
  for (const item of items) {
    const chip = document.createElement("div");
    chip.className = "chip light";
    chip.textContent = item;
    container.appendChild(chip);
  }
}

function formatBudget(value) {
  if (typeof value !== "number" || Number.isNaN(value)) {
    return "—";
  }
  const formatted = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 0 }).format(value);
  return `${formatted} у.е.`;
}

function renderTable(rows) {
  detailsTableEl.innerHTML = "";
  if (!rows || rows.length === 0) {
    const empty = document.createElement("div");
    empty.className = "meta";
    empty.textContent = "Таблица пока не сформирована.";
    detailsTableEl.appendChild(empty);
    return;
  }
  const table = document.createElement("table");
  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  ["Устройство", "Роль", "Почему подходит", "Ограничения"].forEach((title) => {
    const th = document.createElement("th");
    th.textContent = title;
    headRow.appendChild(th);
  });
  thead.appendChild(headRow);
  table.appendChild(thead);

  const tbody = document.createElement("tbody");
  for (const row of rows) {
    const tr = document.createElement("tr");
    [row.device, row.role, row.reason, row.constraints || ""].forEach((cellText) => {
      const td = document.createElement("td");
      td.textContent = cellText || "";
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  detailsTableEl.appendChild(table);
}

function renderDetails(data) {
  if (!data) {
    metricDevicesEl.textContent = "0";
    metricRowsEl.textContent = "0";
    metricBudgetEl.textContent = "—";
    renderChips(selectedDevicesEl, [], "Нет данных");
    renderList(assumptionsEl, [], "Нет данных");
    renderList(compatibilityEl, [], "Нет данных");
    renderList(sourcesEl, [], "Нет данных");
    renderTable([]);
    detailsJsonEl.textContent = "{}";
    reportLinkEl.classList.add("hidden");
    return;
  }

  const selectedDevices = Array.isArray(data?.json?.selected_devices)
    ? data.json.selected_devices
    : [];
  const assumptions = Array.isArray(data?.json?.assumptions) ? data.json.assumptions : [];
  const compatibilityNotes = Array.isArray(data?.json?.compatibility_notes)
    ? data.json.compatibility_notes
    : [];
  const sources = Array.isArray(data?.json?.sources) ? data.json.sources : [];

  metricDevicesEl.textContent = String(selectedDevices.length || 0);
  metricRowsEl.textContent = String(Array.isArray(data.table) ? data.table.length : 0);
  metricBudgetEl.textContent = formatBudget(data?.json?.estimated_budget);

  renderChips(
    selectedDevicesEl,
    selectedDevices.map((item) => {
      let label = item.device_id || "";
      if (item.qty) {
        label += ` x${item.qty}`;
      }
      if (item.role) {
        label += ` · ${item.role}`;
      }
      return label.trim();
    }),
    "Нет выбранных устройств"
  );

  renderList(
    assumptionsEl,
    assumptions,
    "Допущения не указаны",
    (item) => {
      const text = document.createElement("span");
      text.textContent = item;
      return [text];
    }
  );

  renderList(
    compatibilityEl,
    compatibilityNotes,
    "Нет заметок о совместимости",
    (item) => {
      const name = document.createElement("strong");
      name.textContent = item.device_id || "";
      const note = document.createElement("span");
      note.textContent = item.note || "";
      return [name, note];
    }
  );

  renderList(
    sourcesEl,
    sources,
    "Источники не указаны",
    (item) => {
      const doc = document.createElement("strong");
      doc.textContent = item.doc_id || "";
      const chunk = document.createElement("span");
      chunk.textContent = item.chunk_id ? `chunk: ${item.chunk_id}` : "";
      return [doc, chunk];
    }
  );

  renderTable(Array.isArray(data.table) ? data.table : []);

  const jsonPayload = data.json ?? data;
  detailsJsonEl.textContent = JSON.stringify(jsonPayload, null, 2);

  if (data.report_path) {
    reportLinkEl.classList.remove("hidden");
    reportLinkEl.href = `${API_BASE}${data.report_path}`;
  } else {
    reportLinkEl.classList.add("hidden");
  }
}

function toggleSendingState(active) {
  isSending = active;
  sendBtn.disabled = active;
  voiceBtn.disabled = active;
  if (active) {
    sendBtn.textContent = "Отправка...";
  } else {
    sendBtn.textContent = "Отправить";
  }
}

async function sendMessage() {
  const text = promptEl.value.trim();
  if (!text || isSending) return;
  promptEl.value = "";
  promptEl.style.height = "";
  addMessage("user", text);

  const pendingEl = addMessage("assistant", "Готовлю ответ...", {
    pending: true,
    skipHistory: true,
    metaText: "идет обработка",
  });

  toggleSendingState(true);

  try {
    const body = {
      message: text,
      history: chatHistory.slice(0, -1).map((m) => ({ role: m.role, content: m.content })),
    };

    const res = await fetch(`${API_BASE}/chat/message`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });

    if (!res.ok) {
      throw new Error("Ошибка ответа сервера");
    }

    const data = await res.json();
    lastAssistantSummary = data.summary || data.text || "";
    updateMessage(pendingEl, lastAssistantSummary || "Ответ получен, но пустой.");
    appendToHistory("assistant", lastAssistantSummary || "");
    renderDetails(data);
  } catch (e) {
    const msg = e.message || String(e);
    updateMessage(pendingEl, `Ошибка при обращении к ассистенту: ${msg}`);
  } finally {
    toggleSendingState(false);
  }
}

function setupSuggestions() {
  const chips = document.querySelectorAll(".chip[data-suggest]");
  chips.forEach((chip) => {
    chip.addEventListener("click", (event) => {
      event.preventDefault();
      const text = chip.getAttribute("data-suggest") || "";
      if (!text) return;
      promptEl.value = text;
      autoResizePrompt();
      promptEl.focus();
    });
  });
  if (chatEl) {
    chatEl.addEventListener("click", (event) => {
      const target = event.target instanceof Element ? event.target : null;
      const chip = target?.closest(".chip[data-suggest]");
      if (!chip) return;
      event.preventDefault();
      const text = chip.getAttribute("data-suggest") || "";
      if (!text) return;
      promptEl.value = text;
      autoResizePrompt();
      promptEl.focus();
    });
  }
}

function clearChat() {
  chatEl.querySelectorAll(".message").forEach((msg) => msg.remove());
  chatHistory = [];
  lastAssistantSummary = "";
  renderDetails(null);
  setChatEmptyVisible();
}

async function reindexKnowledgeBase() {
  if (!reindexBtn) return;
  const label = reindexBtn.textContent;
  reindexBtn.disabled = true;
  reindexBtn.textContent = "Обновление...";
  try {
    const res = await fetch(`${API_BASE}/ingest/reindex`, { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (res.ok) {
      addMessage("assistant", "Индекс базы знаний обновлен. " + (data.message || ""));
    } else {
      const detail = Array.isArray(data.detail)
        ? data.detail.map((d) => d.msg || d).join(", ")
        : data.detail || res.statusText;
      addMessage("assistant", "Ошибка обновления индекса: " + detail);
    }
  } catch (e) {
    const msg = e.message || String(e);
    addMessage("assistant", "Ошибка запроса обновления индекса: " + msg);
  } finally {
    reindexBtn.disabled = false;
    reindexBtn.textContent = label;
  }
}

async function checkHealth() {
  if (!statusPillEl || !statusTextEl) return;
  try {
    const res = await fetch(`${API_BASE}/health`);
    if (res.ok) {
      statusPillEl.classList.remove("offline");
      statusPillEl.classList.add("online");
      statusTextEl.textContent = "Сервис онлайн";
    } else {
      throw new Error("offline");
    }
  } catch (e) {
    statusPillEl.classList.remove("online");
    statusPillEl.classList.add("offline");
    statusTextEl.textContent = "Нет связи с backend";
  }
}

function autoResizePrompt() {
  promptEl.style.height = "auto";
  promptEl.style.height = Math.min(promptEl.scrollHeight, 140) + "px";
}

sendBtn.addEventListener("click", sendMessage);

promptEl.addEventListener("input", autoResizePrompt);

promptEl.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    sendMessage();
  }
});

if (reindexBtn) reindexBtn.addEventListener("click", reindexKnowledgeBase);
if (clearBtn) clearBtn.addEventListener("click", clearChat);
if (copyJsonBtn) {
  copyJsonBtn.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(detailsJsonEl.textContent || "{}");
      copyJsonBtn.textContent = "JSON скопирован";
      setTimeout(() => {
        copyJsonBtn.textContent = "Скопировать JSON";
      }, 1500);
    } catch (e) {
      copyJsonBtn.textContent = "Не удалось";
      setTimeout(() => {
        copyJsonBtn.textContent = "Скопировать JSON";
      }, 1500);
    }
  });
}

// Голосовой ввод: запись через MediaRecorder, отправка на /chat/voice, подстановка текста в поле
voiceBtn.addEventListener("click", async () => {
  if (!navigator.mediaDevices?.getUserMedia) {
    alert("Микрофон недоступен в этом браузере.");
    return;
  }
  if (isSending) return;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const recorder = new MediaRecorder(stream);
    const chunks = [];
    recorder.ondataavailable = (e) => e.data.size && chunks.push(e.data);
    recorder.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      const blob = new Blob(chunks, { type: "audio/webm" });
      const formData = new FormData();
      formData.append("audio", blob, "audio.webm");
      try {
        const res = await fetch(`${API_BASE}/chat/voice`, {
          method: "POST",
          body: formData,
        });
        const data = await res.json();
        if (data.text) {
          promptEl.value = data.text;
          autoResizePrompt();
        } else if (data.error) {
          addMessage("assistant", "Ошибка распознавания: " + data.error);
        }
      } catch (e) {
        addMessage("assistant", "Ошибка при отправке голоса: " + e.message);
      }
    };
    recorder.start();
    voiceBtn.disabled = true;
    voiceBtn.innerHTML = "<svg width=\"16\" height=\"16\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"1.8\" stroke-linecap=\"round\" stroke-linejoin=\"round\"><rect x=\"6\" y=\"6\" width=\"12\" height=\"12\" rx=\"2\"></rect></svg>";
    setTimeout(() => {
      recorder.stop();
      voiceBtn.disabled = false;
      voiceBtn.innerHTML = "<svg width=\"16\" height=\"16\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"1.8\" stroke-linecap=\"round\" stroke-linejoin=\"round\"><rect x=\"9\" y=\"2\" width=\"6\" height=\"12\" rx=\"3\"></rect><path d=\"M5 10v2a7 7 0 0 0 14 0v-2\"></path><line x1=\"12\" y1=\"19\" x2=\"12\" y2=\"22\"></line></svg>";
    }, 5000);
  } catch (e) {
    alert("Не удалось получить доступ к микрофону: " + e.message);
  }
});

renderDetails(null);
setupSuggestions();
setChatEmptyVisible();
checkHealth();
setInterval(checkHealth, 30000);
