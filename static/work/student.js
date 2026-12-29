(() => {
  const root = document.querySelector(".student-solve");
  if (!root) return;

  const csrf = root.querySelector("[name=csrfmiddlewaretoken]").value;
  const stage = Number(root.dataset.stage);
  const labels = {
    open: "Открыт", correct: "Верно", exhausted: "Попытки исчерпаны", skipped: "Пропущен",
  };
  const formatMessages = {
    number: "Введите число, например −2 или 0,5. Используйте запятую для дробной части.",
    choice: "Выберите один вариант.",
    matching: "Выберите вариант для каждого элемента.",
  };
  const panels = new Map();
  let active;
  let handlingAction = false;

  function valueOf(panel) {
    if (panel.node.dataset.kind === "matching") {
      return Object.fromEntries(panel.inputs.filter(input => input.value).map(input => [input.dataset.input, input.value]));
    }
    return panel.inputs[0].value || null;
  }

  function hasDraft(panel) {
    return JSON.stringify(valueOf(panel)) !== panel.saved;
  }

  function notice(panel, text) {
    panel.node.querySelector("[data-notice]").textContent = text;
  }

  function repaint(panel) {
    const frozen = panel.conflict || (panel.pending && panel.pending.action !== "draft");
    panel.node.querySelector("fieldset").disabled = frozen || panel.state !== "open";
    for (const button of panel.node.querySelectorAll("[data-action]")) {
      button.hidden = button.dataset.action === "unskip" ? panel.state !== "skipped" : panel.state !== "open";
      button.disabled = Boolean(panel.pending || panel.conflict);
    }
    panel.node.querySelector("[data-retry]").hidden = !panel.pending || Boolean(panel.inFlight);
    panel.node.querySelector("[data-reload]").hidden = !panel.conflict;
    panel.number.dataset.state = panel.state;
    panel.number.setAttribute("aria-label", `Номер ${panel.node.dataset.panel}: ${labels[panel.state]}`);
  }

  function apply(target, payload, data) {
    const current = data.current;
    if (!current || current.stage_number !== stage) {
      target.conflict = true;
      notice(target, "Этап или статус работы изменился. Ввод остался на этой странице.");
      return;
    }

    root.querySelector("[data-completed]").textContent = current.progress.completed;
    root.querySelector("[data-correct]").textContent = current.progress.correct;
    const answers = new Map(current.answers.map(answer => [String(answer.position), answer]));
    for (const panel of panels.values()) {
      const answer = answers.get(panel.node.dataset.panel);
      if (!answer) continue;

      const ownDraft = panel === target && payload.action === "draft";
      if (ownDraft) panel.saved = JSON.stringify(payload.value);
      const hasLocalInput = hasDraft(panel) && (panel !== target || ownDraft);
      const baseVersion = ownDraft ? data.version : panel.version;
      if (hasLocalInput && answer.version !== baseVersion) {
        panel.conflict = true;
        notice(panel, "Ответ уже изменился. Ввод остался на этой странице.");
      } else if (!hasLocalInput) {
        for (const input of panel.inputs) {
          const value = input.dataset.input ? answer.value?.[input.dataset.input] : answer.value;
          input.value = value ?? "";
        }
        panel.saved = JSON.stringify(valueOf(panel));
      }

      panel.version = answer.version;
      panel.state = answer.state;
      panel.node.querySelector("[data-attempts]").textContent = answer.attempts_used;
      const result = panel.node.querySelector("[data-result]");
      if (answer.state === "exhausted") {
        result.textContent = "Неверно. Попытки исчерпаны.";
      } else if (answer.state === "open") {
        result.textContent = answer.attempts_used ? "Неверно" : "";
      } else {
        result.textContent = labels[answer.state];
      }
      repaint(panel);
    }
  }

  async function send(panel, payload) {
    panel.pending = payload;
    notice(panel, payload.action === "draft" ? "Сохраняем черновик…" : "Отправляем запрос…");
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 12000);
    try {
      const response = await fetch(panel.node.dataset.url, {
        method: "POST",
        mode: "same-origin",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
        body: JSON.stringify(payload),
        signal: controller.signal,
      });
      if (response.redirected || [401, 403, 404].includes(response.status)) {
        panel.pending = null;
        panel.conflict = true;
        notice(panel, "Доступ изменился. Ввод остался на этой странице.");
        return false;
      }
      if (response.status >= 500) throw new Error("Unconfirmed request");
      const data = await response.json();
      panel.pending = null;
      if (!response.ok) {
        panel.conflict = response.status === 409;
        if (data.code === "answer_format" && payload.action === "check") {
          panel.node.querySelector("[data-result]").textContent = formatMessages[panel.node.dataset.kind];
          notice(panel, "");
          scheduleDraft(panel);
        } else {
          notice(panel, data.message + (panel.conflict ? " Ввод остался на этой странице." : ""));
        }
        return false;
      }
      apply(panel, payload, data);
      if (panel.conflict) return false;
      notice(panel, payload.action === "draft" && !hasDraft(panel) ? "Черновик сохранён." : "");
      return true;
    } catch {
      panel.pending = payload;
      notice(panel, "Нет подтверждения от сервера. Ввод сохранён на этой странице. Повторите запрос.");
      return false;
    } finally {
      clearTimeout(timeout);
    }
  }

  function transmit(panel, payload) {
    panel.inFlight = send(panel, payload).finally(() => {
      panel.inFlight = null;
      repaint(panel);
    });
    repaint(panel);
    return panel.inFlight;
  }

  function payloadFor(panel, action) {
    const payload = {action, stage_number: stage, version: panel.version};
    if (action === "draft" || action === "check") payload.value = valueOf(panel);
    if (action === "check" || action === "draft") {
      const bytes = crypto.getRandomValues(new Uint8Array(16));
      bytes[6] = (bytes[6] & 15) | 64;
      bytes[8] = (bytes[8] & 63) | 128;
      const hex = Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("");
      payload.request_id = `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
    }
    return payload;
  }

  async function flushDraft(panel) {
    clearTimeout(panel.timer);
    if (panel.inFlight && !await panel.inFlight) return false;
    while (hasDraft(panel) && !panel.pending && !panel.conflict) {
      if (!await transmit(panel, payloadFor(panel, "draft"))) return false;
    }
    return !panel.pending && !panel.conflict;
  }

  function scheduleDraft(panel) {
    clearTimeout(panel.timer);
    panel.timer = setTimeout(() => {
      if (!handlingAction && panel === active) void flushDraft(panel);
    }, 650);
  }

  function show(panel) {
    if (active) {
      active.node.hidden = true;
      active.number.setAttribute("aria-current", "false");
    }
    active = panel;
    panel.node.hidden = false;
    panel.number.setAttribute("aria-current", "true");
    window.ZadachnikDisplay?.refit();
  }

  async function handle(action) {
    if (handlingAction) return;
    handlingAction = true;
    try {
      await action();
    } finally {
      handlingAction = false;
    }
  }

  for (const node of root.querySelectorAll("[data-panel]")) {
    const number = root.querySelector(`[data-number="${node.dataset.panel}"]`);
    const panel = {
      node, number, inputs: [...node.querySelectorAll("[data-input]")],
      version: Number(node.dataset.version), state: node.dataset.state,
    };
    panel.saved = JSON.stringify(valueOf(panel));
    panels.set(number, panel);
    for (const input of panel.inputs) {
      input.addEventListener("input", () => {
        if (!panel.pending && !panel.conflict) notice(panel, "Черновик ещё не сохранён.");
        scheduleDraft(panel);
      });
    }
    repaint(panel);
  }

  root.addEventListener("click", event => {
    const button = event.target.closest("button");
    if (!button || !active) return;
    if (panels.has(button)) {
      const next = panels.get(button);
      if (next !== active) void handle(async () => {
        if (await flushDraft(active)) show(next);
      });
      return;
    }
    const panel = active;
    if (button.hasAttribute("data-retry")) {
      void handle(async () => {
        if (panel.pending && await transmit(panel, panel.pending)) await flushDraft(panel);
      });
    } else if (button.dataset.action) {
      void handle(async () => {
        const action = button.dataset.action;
        if (action === "skip" && !await flushDraft(panel)) return;
        if (panel.pending || panel.conflict) return;
        clearTimeout(panel.timer);
        await transmit(panel, payloadFor(panel, action));
      });
    }
  });

  if (panels.size) show(panels.values().next().value);
  window.addEventListener("beforeunload", event => {
    if ([...panels.values()].some(panel => hasDraft(panel) || panel.pending)) {
      event.preventDefault();
      event.returnValue = "";
    }
  });
})();
