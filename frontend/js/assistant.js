/* NEXUS AI Intelligent Voice & Chat Assistant Controller (EN / TA) */
const NexusAssistant = {
  sessionId: (() => {
    try {
      let id = localStorage.getItem("nexus_assistant_session");
      if (!id) {
        id = "sess_" + Math.random().toString(36).slice(2, 10);
        localStorage.setItem("nexus_assistant_session", id);
      }
      return id;
    } catch (_) {
      return "default";
    }
  })(),
  ttsEnabled: true,
  recognition: null,
  listening: false,
  messages: [],
  chartCounter: 0,

  getLang() {
    return document.getElementById("assistantLang")?.value || "en-US";
  },

  setStatus(text) {
    const l1 = document.getElementById("voiceStatusLabel");
    const l2 = document.getElementById("drawerVoiceStatus");
    if (l1) l1.textContent = text;
    if (l2) l2.textContent = text;
  },

  formatMarkdownLight(text) {
    return escapeHtml(text)
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/\*(.+?)\*/g, "<em>$1</em>")
      .replace(/\n/g, "<br/>");
  },

  init() {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      this.setStatus("Voice recognition unavailable in this browser — typed chat active.");
    } else {
      this.recognition = new SpeechRec();
      this.recognition.interimResults = false;
      this.recognition.maxAlternatives = 1;
      this.recognition.onresult = (event) => {
        const transcript = event.results?.[0]?.[0]?.transcript || "";
        if (transcript) {
          this.sendMessage(transcript);
        }
      };
      this.recognition.onerror = (event) => {
        this.listening = false;
        this.updateMicButtons();
        this.setStatus(`Voice error (${event.error}). Check mic permission or type below.`);
      };
      this.recognition.onend = () => {
        this.listening = false;
        this.updateMicButtons();
      };
    }

    // Wire forms & controls
    const bindForm = (formId, inputId) => {
      const form = document.getElementById(formId);
      const input = document.getElementById(inputId);
      if (!form || !input) return;
      form.addEventListener("submit", (e) => {
        e.preventDefault();
        const val = input.value.trim();
        if (!val) return;
        input.value = "";
        this.sendMessage(val);
      });
    };
    bindForm("fullChatForm", "fullChatInput");
    bindForm("drawerChatForm", "drawerChatInput");

    document.getElementById("fullMicBtn")?.addEventListener("click", () => this.toggleMic());
    document.getElementById("drawerMicBtn")?.addEventListener("click", () => this.toggleMic());

    document.getElementById("ttsToggleBtn")?.addEventListener("click", (e) => {
      this.ttsEnabled = !this.ttsEnabled;
      e.currentTarget.classList.toggle("active", this.ttsEnabled);
      e.currentTarget.textContent = this.ttsEnabled ? "🔊 Voice On" : "🔇 Voice Off";
      if (!this.ttsEnabled && window.speechSynthesis) window.speechSynthesis.cancel();
    });

    document.getElementById("clearChatBtn")?.addEventListener("click", async () => {
      await NexusAPI.clearAssistant(this.sessionId);
      this.messages = [];
      this.renderAll();
      toast("Conversation cleared.", "info");
    });

    document.getElementById("fullChatSuggestions")?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-prompt]");
      if (btn) this.sendMessage(btn.dataset.prompt);
    });

    // Floating Drawer controls
    document.getElementById("assistantFab")?.addEventListener("click", () => {
      document.getElementById("assistantDrawer")?.classList.toggle("hidden");
      this.renderAll();
    });
    document.getElementById("closeDrawerBtn")?.addEventListener("click", () => {
      document.getElementById("assistantDrawer")?.classList.add("hidden");
    });
    document.getElementById("expandAssistantBtn")?.addEventListener("click", () => {
      document.getElementById("assistantDrawer")?.classList.add("hidden");
      switchView("assistant");
    });

    this.loadHistory();
  },

  updateMicButtons() {
    ["fullMicBtn", "drawerMicBtn"].forEach((id) => {
      document.getElementById(id)?.classList.toggle("listening", this.listening);
    });
  },

  toggleMic() {
    if (!this.recognition) {
      toast("Browser speech recognition is unavailable. Please type your question.", "info");
      return;
    }
    if (this.listening) {
      this.recognition.stop();
      this.listening = false;
      this.setStatus("Stopped listening.");
    } else {
      try {
        this.recognition.lang = this.getLang();
        this.recognition.start();
        this.listening = true;
        this.setStatus(`Listening (${this.getLang()})… Speak your weather question.`);
      } catch (err) {
        this.listening = false;
        this.setStatus("Microphone permission required — typed chat available.");
      }
    }
    this.updateMicButtons();
  },

  speak(text) {
    if (!this.ttsEnabled || !window.speechSynthesis || !text) return;
    try {
      window.speechSynthesis.cancel();
      const utt = new SpeechSynthesisUtterance(text);
      utt.lang = this.getLang();
      utt.rate = 1.0;
      window.speechSynthesis.speak(utt);
    } catch (_) {}
  },

  async loadHistory() {
    try {
      const res = await NexusAPI.assistantHistory(this.sessionId);
      this.messages = res.messages || [];
      this.renderAll();
    } catch (_) {}
  },

  renderAll() {
    const containers = ["fullChatMessages", "drawerChatMessages"];
    containers.forEach((cid) => {
      const box = document.getElementById(cid);
      if (!box) return;
      if (!this.messages.length) {
        box.innerHTML = `
          <div class="chat-msg assistant">
            Ask me about <strong>live weather</strong>, <strong>7-day ML temperature or rainfall forecasts</strong>, <strong>anomaly detection</strong>, <strong>climate trends</strong>, or <strong>multi-city comparisons</strong>. Follow-ups like <em>"Compare it with Chennai"</em> remember your context!
          </div>`;
        return;
      }
      const chartsToDraw = [];
      box.innerHTML = this.messages.map((m) => {
        const meta = m.metadata || {};
        const cardsHtml = (meta.cards && meta.cards.length)
          ? `<div class="chat-cards">${meta.cards.map((c) => `
              <div class="chat-mini-card"><small>${escapeHtml(c.label)}</small><strong>${escapeHtml(c.value)}</strong><span>${escapeHtml(c.meta || "")}</span></div>`).join("")}</div>`
          : "";
        let chartHtml = "";
        if (meta.chart && cid === "fullChatMessages") {
          const chartId = `asstChart_${++this.chartCounter}`;
          chartHtml = `<div class="chat-mini-chart" id="${chartId}"></div>`;
          chartsToDraw.push({ id: chartId, data: meta.chart });
        }
        const sourceHtml = meta.data_source
          ? `<div class="chat-meta">Source: ${escapeHtml(meta.data_source)}${meta.limitations ? " · " + escapeHtml(meta.limitations) : ""}</div>`
          : "";
        return `<div class="chat-msg ${m.role === "user" ? "user" : "assistant"}">${this.formatMarkdownLight(m.content)}${cardsHtml}${chartHtml}${sourceHtml}</div>`;
      }).join("");
      box.scrollTop = box.scrollHeight;

      chartsToDraw.forEach((c) => {
        try { NexusCharts.renderAssistantMiniChart(c.id, c.data); } catch (_) {}
      });
    });
  },

  async sendMessage(text) {
    this.messages.push({ role: "user", content: text, metadata: {} });
    this.renderAll();
    this.setStatus("Querying live NEXUS AI backend…");

    try {
      const res = await NexusAPI.assistantChat({
        message: text,
        session_id: this.sessionId,
        language: this.getLang(),
        active_city: state.activeCity,
      });
      this.messages.push({
        role: "assistant",
        content: res.reply,
        metadata: {
          cards: res.cards,
          chart: res.chart,
          suggestions: res.suggestions,
          data_source: res.data_source,
          limitations: res.limitations,
        },
      });
      if (res.suggestions && res.suggestions.length) {
        const sugBox = document.getElementById("fullChatSuggestions");
        if (sugBox) {
          sugBox.innerHTML = res.suggestions.map((s) => `<button class="chip-btn" data-prompt="${escapeHtml(s)}">${escapeHtml(s)}</button>`).join("");
        }
      }
      this.renderAll();
      this.setStatus(`Grounded reply (${res.intent}) · ${this.getLang()}`);
      this.speak(res.speak_text);
    } catch (err) {
      this.messages.push({ role: "assistant", content: `Error: ${err.message}`, metadata: {} });
      this.renderAll();
      this.setStatus("Backend error — please retry.");
    }
  },
};
