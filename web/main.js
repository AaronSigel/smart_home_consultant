const API_BASE = "http://localhost:8000";

const chatEl = document.getElementById("chat");
const promptEl = document.getElementById("prompt");
const sendBtn = document.getElementById("send-btn");
const voiceBtn = document.getElementById("voice-btn");
const ttsBtn = document.getElementById("tts-btn");
const imageBtn = document.getElementById("image-btn");
const imageInput = document.getElementById("image-input");
const detailsTableEl = document.getElementById("details-table");
const detailsJsonEl = document.getElementById("details-json");

let lastAssistantSummary = "";
let pendingImageBase64 = null;
// История диалога для контекста (последние 10 сообщений)
const MAX_HISTORY_MESSAGES = 10;
let chatHistory = [];

function addMessage(role, text) {
  const div = document.createElement("div");
  div.className = `message ${role}`;
  div.textContent = text;
  chatEl.appendChild(div);
  chatEl.scrollTop = chatEl.scrollHeight;
  chatHistory.push({ role, content: text });
  if (chatHistory.length > MAX_HISTORY_MESSAGES) {
    chatHistory = chatHistory.slice(-MAX_HISTORY_MESSAGES);
  }
}

function renderDetails(data) {
  if (!data) return;

  // Таблица
  if (Array.isArray(data.table) && data.table.length > 0) {
    const table = document.createElement("table");
    const thead = document.createElement("thead");
    thead.innerHTML =
      "<tr><th>Устройство</th><th>Роль</th><th>Почему подходит</th><th>Ограничения</th></tr>";
    table.appendChild(thead);

    const tbody = document.createElement("tbody");
    for (const row of data.table) {
      const tr = document.createElement("tr");
      tr.innerHTML = `<td>${row.device}</td><td>${row.role}</td><td>${row.reason}</td><td>${
        row.constraints || ""
      }</td>`;
      tbody.appendChild(tr);
    }
    table.appendChild(tbody);
    detailsTableEl.innerHTML = "";
    detailsTableEl.appendChild(table);
  } else {
    detailsTableEl.innerHTML = "<em>Таблица пока не сформирована.</em>";
  }

  // JSON
  detailsJsonEl.textContent = JSON.stringify(data.json ?? data, null, 2);

  // Ссылка на отчёт
  const reportLinkEl = document.getElementById("report-link-wrap");
  if (reportLinkEl) {
    if (data.report_path) {
      reportLinkEl.style.display = "block";
      const a = document.getElementById("report-link");
      if (a) {
        a.href = API_BASE + data.report_path;
        a.textContent = "Скачать отчёт";
      }
    } else {
      reportLinkEl.style.display = "none";
    }
  }
}

async function sendMessage() {
  const text = promptEl.value.trim();
  if (!text && !pendingImageBase64) return;
  promptEl.value = "";
  const displayText = text || "(вопрос по изображению)";
  addMessage("user", displayText + (pendingImageBase64 ? " [прикреплено изображение]" : ""));

  try {
    const body = {
      message: text || "Что на изображении? Подбери устройства по контексту.",
      history: chatHistory.slice(0, -1).map((m) => ({ role: m.role, content: m.content })),
    };
    if (pendingImageBase64) {
      body.image_base64 = pendingImageBase64;
      pendingImageBase64 = null;
    }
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
    addMessage("assistant", lastAssistantSummary || JSON.stringify(data));
    renderDetails(data);
  } catch (e) {
    addMessage("assistant", "Ошибка при обращении к ассистенту: " + e.message);
  }
}

imageBtn.addEventListener("click", () => imageInput.click());
imageInput.addEventListener("change", (e) => {
  const file = e.target.files?.[0];
  if (!file || !file.type.startsWith("image/")) return;
  const reader = new FileReader();
  reader.onload = () => {
    const dataUrl = reader.result;
    pendingImageBase64 = dataUrl.replace(/^data:image\/\w+;base64,/, "");
  };
  reader.readAsDataURL(file);
  e.target.value = "";
});

sendBtn.addEventListener("click", sendMessage);
promptEl.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    sendMessage();
  }
});

// Простейший TTS через браузер (локальный, без внешних API)
ttsBtn.addEventListener("click", () => {
  if (!("speechSynthesis" in window)) {
    alert("Браузер не поддерживает TTS (speechSynthesis).");
    return;
  }
  if (!lastAssistantSummary) {
    return;
  }
  const utterance = new SpeechSynthesisUtterance(lastAssistantSummary);
  utterance.lang = "ru-RU";
  window.speechSynthesis.speak(utterance);
});

// Голосовой ввод: запись через MediaRecorder, отправка на /chat/voice, подстановка текста в поле
voiceBtn.addEventListener("click", async () => {
  if (!navigator.mediaDevices?.getUserMedia) {
    alert("Микрофон недоступен в этом браузере.");
    return;
  }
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
        } else if (data.error) {
          addMessage("assistant", "Ошибка распознавания: " + data.error);
        }
      } catch (e) {
        addMessage("assistant", "Ошибка при отправке голоса: " + e.message);
      }
    };
    recorder.start();
    voiceBtn.textContent = "⏹";
    voiceBtn.disabled = true;
    setTimeout(() => {
      recorder.stop();
      voiceBtn.textContent = "🎙";
      voiceBtn.disabled = false;
    }, 5000);
  } catch (e) {
    alert("Не удалось получить доступ к микрофону: " + e.message);
  }
});

