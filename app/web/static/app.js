(() => {
  const sessionId = "web-" + Math.random().toString(36).slice(2, 10);

  const messagesEl = document.getElementById("messages");
  const formEl = document.getElementById("chat-form");
  const inputEl = document.getElementById("chat-input");
  const sendBtn = document.getElementById("send-btn");
  const resetBtn = document.getElementById("reset-btn");
  const ollamaBadge = document.getElementById("ollama-badge");
  const replayBanner = document.getElementById("replay-banner");
  const envBanner = document.getElementById("env-banner");
  const unavailableBanner = document.getElementById("unavailable-banner");
  const capMeta = document.getElementById("cap-meta");
  const capList = document.getElementById("cap-list");

  function appendMessage(role, text, meta) {
    const wrapper = document.createElement("div");
    wrapper.className = "msg " + (role === "user" ? "msg-user" : "msg-assistant");

    const roleEl = document.createElement("div");
    roleEl.className = "msg-role";
    roleEl.textContent = role === "user" ? "You" : "Assistant";
    wrapper.appendChild(roleEl);

    const bodyEl = document.createElement("div");
    bodyEl.className = "msg-body";
    // Always render model and user text via textContent to prevent XSS.
    bodyEl.textContent = text;
    wrapper.appendChild(bodyEl);

    if (meta && (meta.used_fallback_router || (Array.isArray(meta.tools_used) && meta.tools_used.length > 0))) {
      const toolsRow = document.createElement("div");
      toolsRow.className = "tools-row";
      if (meta.used_fallback_router) {
        const fbChip = document.createElement("span");
        fbChip.className = "tool-chip";
        fbChip.textContent = "router fallback (LLM unavailable)";
        toolsRow.appendChild(fbChip);
      }
      const hits = new Set(meta.cache_hits || []);
      for (const toolId of meta.tools_used || []) {
        const chip = document.createElement("span");
        chip.className = "tool-chip";
        chip.textContent = hits.has(toolId) ? toolId + " (cached)" : toolId;
        toolsRow.appendChild(chip);
      }
      wrapper.appendChild(toolsRow);
    }

    if (meta && Array.isArray(meta.tool_results) && meta.tool_results.length > 0) {
      const details = document.createElement("details");
      details.className = "data-details";
      const summary = document.createElement("summary");
      summary.textContent = "Data used (" + meta.tool_results.length + " tool result(s))";
      const pre = document.createElement("pre");
      pre.textContent = JSON.stringify(meta.tool_results, null, 2);
      details.appendChild(summary);
      details.appendChild(pre);
      wrapper.appendChild(details);
    }

    messagesEl.appendChild(wrapper);
    messagesEl.scrollTop = messagesEl.scrollHeight;
  }

  async function loadCapabilities() {
    try {
      const res = await fetch("/api/capabilities");
      const data = await res.json();

      if (data.ollama_reachable) {
        ollamaBadge.textContent = "Ollama: " + data.ollama_model;
        ollamaBadge.className = "badge badge-ok";
      } else {
        ollamaBadge.textContent = "Ollama: unreachable (router fallback)";
        ollamaBadge.className = "badge badge-warn";
      }

      if (data.replay_mode) {
        replayBanner.classList.remove("hidden");
      } else {
        replayBanner.classList.add("hidden");
      }

      if (data.environment && data.environment !== "bare_metal") {
        envBanner.textContent =
          "Environment: " +
          data.environment +
          " — answers describe the virtual/container environment, not necessarily the physical host.";
        envBanner.classList.remove("hidden");
      } else {
        envBanner.classList.add("hidden");
      }

      const unavailable = (data.tools || []).filter((t) => !t.available);
      if (unavailable.length > 0) {
        unavailableBanner.textContent =
          "Unavailable tools: " +
          unavailable.map((t) => t.tool_id + " (" + (t.reason || "unavailable") + ")").join("; ");
        unavailableBanner.classList.remove("hidden");
      } else {
        unavailableBanner.classList.add("hidden");
      }

      capMeta.textContent = "Environment: " + data.environment + " | Model: " + data.ollama_model;
      capList.textContent = "";
      for (const tool of data.tools || []) {
        const li = document.createElement("li");
        li.className = "cap-item";
        const name = document.createElement("div");
        name.textContent = tool.tool_id;
        const status = document.createElement("div");
        status.className = tool.available ? "cap-status-ok" : "cap-status-no";
        status.textContent = tool.available ? "available" : "unavailable: " + (tool.reason || "");
        li.appendChild(name);
        li.appendChild(status);
        capList.appendChild(li);
      }
    } catch (err) {
      ollamaBadge.textContent = "Capabilities error";
      ollamaBadge.className = "badge badge-warn";
    }
  }

  async function sendMessage(text) {
    appendMessage("user", text);
    inputEl.value = "";
    sendBtn.disabled = true;

    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: sessionId, message: text }),
      });
      if (!res.ok) {
        const errPayload = await res.json().catch(() => ({}));
        appendMessage("assistant", "Error: " + (errPayload.detail || res.statusText));
        return;
      }
      const reply = await res.json();
      appendMessage("assistant", reply.answer, reply);
    } catch (err) {
      appendMessage("assistant", "Network error communicating with backend.");
    } finally {
      sendBtn.disabled = false;
      inputEl.focus();
    }
  }

  formEl.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = inputEl.value.trim();
    if (text) {
      sendMessage(text);
    }
  });

  document.querySelectorAll(".chip-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const prompt = btn.getAttribute("data-prompt");
      if (prompt) {
        sendMessage(prompt);
      }
    });
  });

  resetBtn.addEventListener("click", async () => {
    await fetch("/api/reset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId }),
    });
    messagesEl.textContent = "";
  });

  loadCapabilities();
})();
