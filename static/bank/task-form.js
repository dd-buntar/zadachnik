(function () {
  "use strict";

  function option(value, label) {
    const node = document.createElement("option");
    node.value = value;
    node.textContent = label;
    return node;
  }

  function matchingLetter(index) {
    const alphabet = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ";
    let label = "";
    do {
      label = alphabet[index % alphabet.length] + label;
      index = Math.floor(index / alphabet.length) - 1;
    } while (index >= 0);
    return label;
  }

  async function savedLocation(response) {
    if (response.redirected || !response.ok ||
        response.headers.get("Content-Type")?.split(";")[0].trim() !== "application/json") return null;
    try {
      const { saved, location } = await response.json();
      if (saved !== true || typeof location !== "string" ||
          !location.startsWith("/") || location.startsWith("//")) return null;
      const target = new URL(location, window.location.origin);
      return target.origin === window.location.origin ? target.href : null;
    } catch {
      return null;
    }
  }

  function init(root, formIndex) {
    const find = (selector) => root.querySelector(selector);
    const form = root.closest("form");
    if (!form) return;
    form.setAttribute("enctype", "multipart/form-data");
    const type = find('[name="task_type"]');
    const points = find('[name="max_points"]');
    const optionList = find("[data-options]");
    const elementList = find("[data-elements]");
    const rules = find("[data-matching-rules]");
    const addOption = find("[data-add-option]");
    const addElement = find("[data-add-element]");
    const singleWarning = find("[data-single-warning]");
    const rowTemplate = find("[data-editor-row]");
    const ruleTemplate = find("[data-rule-row]");
    const openPreview = find("[data-open-preview]");
    const preview = find("[data-task-preview]");
    const previewContent = preview.querySelector("[data-preview-content]");
    const blockTemplate = find("[data-preview-blocks]");
    const initial = JSON.parse(find('script[type="application/json"]').textContent);
    const cardFields = root.querySelectorAll(".ta-metadata :is(input, select, textarea), [name=numeric_answer]");
    const sectionEditors = root.querySelectorAll("[data-task-editor]");
    const drafts = new Map();
    const existingRefs = new Set([...(initial.options || []), ...(initial.elements || [])]
      .map((row) => row.ref));
    let refCounter = 0;
    let scenario = type.value;
    let draft;
    let extendedPoints = isExtended(scenario) ? points.value : "";
    let initialState;

    const sendStatus = document.createElement("div");
    sendStatus.className = "ta-send-status";
    sendStatus.setAttribute("role", "status");
    form.before(sendStatus);
    // Student controls must not belong to the author form or its FormData.
    form.after(preview);

    function isExtended(value) {
      return value === "extended" || value === "proof";
    }

    function editState() {
      const state = Array.from(cardFields, (field) => field.value);
      state.push(isExtended(scenario) ? points.value : extendedPoints);
      const editors = [...sectionEditors];
      for (const [type, { options, elements, answer }] of drafts) {
        if (!options.length && !elements.length && !answer) continue;
        state.push(JSON.stringify([
          type, answer, options.map((row) => row.ref),
          elements.map((row) => [row.ref, row.allowed, row.answer]),
        ]));
        editors.push(...options.map((row) => row.editor), ...elements.map((row) => row.editor));
      }
      for (const editor of editors) {
        // Keep File references and positions: two files can have identical metadata.
        state.push(null, ...window.ZadachnikBlockEditor.editState(editor));
      }
      return state;
    }

    function warnBeforeUnload(event) {
      event.preventDefault();
      event.returnValue = true;
    }

    function syncUnloadWarning() {
      if (!initialState) return;
      const state = editState();
      const dirty = state.length !== initialState.length ||
        state.some((value, index) => value !== initialState[index]);
      if (dirty) window.addEventListener("beforeunload", warnBeforeUnload);
      else window.removeEventListener("beforeunload", warnBeforeUnload);
    }

    function newRef() {
      let ref;
      do {
        ref = `new-${++refCounter}`;
      } while (existingRefs.has(ref));
      return ref;
    }

    function makeRow(data, group) {
      const node = rowTemplate.content.firstElementChild.cloneNode(true);
      const editor = node.querySelector("[data-task-editor]");
      const payload = node.querySelector("[data-payload]");
      payload.removeAttribute("name");
      payload.value = JSON.stringify(data.blocks);
      const radio = node.querySelector('input[type="radio"]');
      radio.value = data.ref;
      const row = {
        node, editor, payload, radio, ref: data.ref,
        allowed: data.allowed || [], answer: data.answer || ""
      };
      radio.addEventListener("change", () => {
        draft.answer = row.ref;
        singleWarning.hidden = true;
      });

      const up = node.querySelector("[data-up]");
      const down = node.querySelector("[data-down]");
      const remove = node.querySelector("[data-remove]");
      up.addEventListener("click", () => move(row, group, -1, up, down));
      down.addEventListener("click", () => move(row, group, 1, down, up));
      remove.addEventListener("click", () => {
        const rows = draft[group];
        const index = rows.indexOf(row);
        rows.splice(index, 1);
        window.ZadachnikBlockEditor.dispose(row.editor);
        if (group === "options") {
          if (draft.answer === row.ref) draft.answer = "";
          for (const element of draft.elements) {
            element.allowed = element.allowed.filter((ref) => ref !== row.ref);
            if (element.answer === row.ref) element.answer = "";
          }
        }
        renderRows();
        const next = rows[Math.min(index, rows.length - 1)];
        (next ? next.node.querySelector("[data-remove]") :
          group === "options" ? addOption : addElement).focus();
      });
      return row;
    }

    function move(row, group, offset, button, otherButton) {
      const rows = draft[group];
      const index = rows.indexOf(row);
      const target = index + offset;
      if (target < 0 || target >= rows.length) return;
      [rows[index], rows[target]] = [rows[target], rows[index]];
      renderRows();
      (button.disabled ? otherButton : button).focus();
    }

    function renderList(rows, list, title, singleChoice) {
      list.replaceChildren(...rows.map((row) => row.node));
      rows.forEach((row, index) => {
        const label = `${title} ${index + 1}`;
        row.node.querySelector("[data-row-title]").textContent = label;
        row.editor.setAttribute("aria-label", `Содержание: ${label.toLowerCase()}`);
        row.node.querySelector("[data-correct-choice]").hidden = !singleChoice;
        row.radio.disabled = !singleChoice;
        row.radio.checked = singleChoice && row.ref === draft.answer;
        row.radio.setAttribute("aria-label", `${label} — правильный`);
        const up = row.node.querySelector("[data-up]");
        const down = row.node.querySelector("[data-down]");
        up.disabled = index === 0;
        down.disabled = index === rows.length - 1;
        up.setAttribute("aria-label", `${label}: переместить вверх`);
        down.setAttribute("aria-label", `${label}: переместить вниз`);
        row.node.querySelector("[data-remove]").setAttribute("aria-label", `Удалить: ${label.toLowerCase()}`);
        window.ZadachnikBlockEditor.mount(row.editor);
      });
    }

    function renderRule(element, index) {
      const node = ruleTemplate.content.firstElementChild.cloneNode(true);
      node.querySelector("[data-rule-title]").textContent = `Элемент ${index + 1}`;
      const allowed = node.querySelector("[data-allowed]");
      const answer = node.querySelector("[data-match-answer]");
      const warning = node.querySelector("[data-match-warning]");
      const allowedWarning = node.querySelector("[data-allowed-warning]");

      function updateAnswer() {
        const choices = [option("", "Выберите вариант")];
        draft.options.forEach((row, position) => {
          if (element.allowed.includes(row.ref)) {
            choices.push(option(row.ref, `Вариант ${position + 1}`));
          }
        });
        if (!choices.some((choice) => choice.value === element.answer)) element.answer = "";
        answer.replaceChildren(...choices);
        answer.value = element.answer;
        answer.disabled = choices.length === 1;
        warning.hidden = Boolean(element.answer);
        allowedWarning.hidden = !answer.disabled;
      }

      draft.options.forEach((row, position) => {
        const label = document.createElement("label");
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.checked = element.allowed.includes(row.ref);
        checkbox.addEventListener("change", () => {
          element.allowed = checkbox.checked
            ? [...element.allowed, row.ref]
            : element.allowed.filter((ref) => ref !== row.ref);
          updateAnswer();
        });
        label.append(checkbox, ` Вариант ${position + 1}`);
        allowed.append(label);
      });
      answer.addEventListener("change", () => {
        element.answer = answer.value;
        warning.hidden = Boolean(element.answer);
      });
      updateAnswer();
      return node;
    }

    function renderRows() {
      const singleChoice = scenario === "choice" || scenario === "extended";
      if (!draft.options.some((row) => row.ref === draft.answer)) draft.answer = "";
      renderList(draft.options, optionList, "Вариант", singleChoice);
      renderList(draft.elements, elementList, "Элемент", false);
      singleWarning.hidden = !singleChoice || Boolean(draft.answer);
      rules.replaceChildren(...draft.elements.map(renderRule));
      syncUnloadWarning();
    }

    function openScenario(value) {
      scenario = value;
      if (!drafts.has(value)) drafts.set(value, { options: [], elements: [], answer: "" });
      draft = drafts.get(value);
      for (const section of root.querySelectorAll("[data-for]")) {
        section.hidden = !section.dataset.for.split(" ").includes(value);
        if (section instanceof HTMLFieldSetElement) section.disabled = section.hidden;
      }
      points.readOnly = !isExtended(value);
      points.value = points.readOnly ? "1" : extendedPoints;
      renderRows();
    }

    function addRow(group) {
      const row = makeRow({ ref: newRef(), blocks: [] }, group);
      if (group === "elements") row.allowed = draft.options.map((item) => item.ref);
      draft[group].push(row);
      renderRows();
      row.node.querySelector('[data-action="add-text"]').click();
    }

    function serializeRow(row) {
      return { ref: row.ref, blocks: JSON.parse(row.payload.value) };
    }

    function previewBlocks(editor) {
      const blocks = window.ZadachnikBlockEditor.previewBlocks(editor);
      return window.ZadachnikDisplay.createBlocks(blocks, blockTemplate);
    }

    function previewSection(parent, label) {
      const section = document.createElement("fieldset");
      section.className = "ta-section task-content-section";
      const legend = document.createElement("legend");
      legend.className = "task-content-heading";
      legend.textContent = label;
      section.append(legend);
      parent.append(section);
      return section;
    }

    function previewInput(type, text) {
      const label = document.createElement("label");
      const input = document.createElement("input");
      input.type = type;
      label.append(input);
      if (text) label.append(` ${text}`);
      return label;
    }

    function previewChoices() {
      const title = scenario === "extended"
        ? "Выберите одну комбинацию ответов на все подпункты" : "Варианты ответа";
      const section = previewSection(previewContent, title);
      if (!draft.options.length) section.append("Варианты пока не добавлены.");
      draft.options.forEach((row, index) => {
        const item = document.createElement("div");
        item.className = "ta-row ta-preview-choice task-content-row task-content-item";
        const radio = document.createElement("input");
        radio.type = "radio";
        radio.name = `preview-choice-${formIndex}`;
        const blocks = previewBlocks(row.editor);
        blocks.id = `${radio.name}-label-${index + 1}`;
        if (blocks.textContent.trim() || blocks.querySelector("img[alt]:not([alt=''])")) {
          radio.setAttribute("aria-labelledby", blocks.id);
        } else {
          radio.setAttribute("aria-label", `Вариант ${index + 1}`);
        }
        blocks.addEventListener("click", () => {
          radio.focus({ preventScroll: true });
          radio.click();
        });
        item.append(radio, blocks);
        section.append(item);
      });
    }

    function previewMatching() {
      const elements = previewSection(previewContent, "Установите соответствие");
      const options = previewSection(previewContent, "Варианты ответа");
      const appendItem = (section, editor, marker) => {
        const item = document.createElement("div");
        const label = document.createElement("span");
        item.className = "ta-row ta-preview-match-item task-content-row task-content-item";
        label.textContent = `${marker})`;
        item.append(label, previewBlocks(editor));
        section.append(item);
      };
      if (!draft.elements.length) elements.append("Элементы пока не добавлены.");
      if (!draft.options.length) options.append("Варианты пока не добавлены.");
      draft.elements.forEach((row, index) => appendItem(elements, row.editor, matchingLetter(index)));
      draft.options.forEach((row, index) => appendItem(options, row.editor, index + 1));
      if (!draft.elements.length) return;

      const scroll = document.createElement("div");
      scroll.className = "ta-preview-match-scroll";
      scroll.tabIndex = 0;
      scroll.setAttribute("role", "region");
      scroll.setAttribute("aria-label", "Таблица ответа");
      const table = document.createElement("table");
      const headings = table.createTHead().insertRow();
      const cells = table.createTBody().insertRow();
      draft.elements.forEach((element, index) => {
        const heading = document.createElement("th");
        heading.id = `preview-match-${formIndex}-${index + 1}`;
        heading.scope = "col";
        heading.textContent = matchingLetter(index);
        headings.append(heading);
        const select = document.createElement("select");
        select.setAttribute("aria-labelledby", heading.id);
        select.append(option("", ""));
        draft.options.forEach((row, position) => {
          if (element.allowed.includes(row.ref)) {
            const number = String(position + 1);
            select.append(option(number, number));
          }
        });
        select.disabled = select.options.length === 1;
        cells.insertCell().append(select);
      });
      scroll.append(table);
      previewSection(previewContent, "Ответ").append(scroll);
    }

    function showPreview() {
      if (submitting) return;
      previewContent.replaceChildren();
      const statement = previewSection(previewContent, "Условие");
      const content = previewBlocks(find('[data-task-editor][data-field="statement"]'));
      if (!content.childNodes.length) content.textContent = "Условие пока не заполнено.";
      statement.append(content);

      const hint = previewBlocks(find('[data-task-editor][data-field="hint"]'));
      if (hint.childNodes.length) {
        const details = document.createElement("details");
        details.className = "ta-section";
        const summary = document.createElement("summary");
        summary.textContent = "Подсказка";
        details.append(summary, hint);
        details.addEventListener("toggle", () => {
          if (details.open) window.ZadachnikDisplay.render(hint);
        });
        previewContent.append(details);
      }

      if (scenario === "number") {
        const label = previewInput("text", "");
        label.prepend("Числовой ответ ");
        label.querySelector("input").inputMode = "decimal";
        const section = previewSection(previewContent, "Ответ");
        const help = document.createElement("p");
        help.className = "ta-help";
        help.textContent = "Десятичную дробь вводите через запятую.";
        section.append(label, help);
      } else if (scenario === "proof") {
        const section = previewSection(previewContent, "Доказательство");
        const help = document.createElement("p");
        help.textContent = "Запишите доказательство. Конечный ответ не требуется.";
        section.append(help, previewInput("checkbox", "Закончил решение"));
      } else if (scenario === "matching") {
        previewMatching();
      } else {
        previewChoices();
      }
      openPreview.focus({ preventScroll: true });
      preview.showModal();
      window.ZadachnikDisplay.render(preview);
    }

    openPreview.addEventListener("click", showPreview);
    preview.querySelector("[data-close-preview]").addEventListener("click", () => preview.close());
    preview.addEventListener("close", () => {
      if (!preview.open) previewContent.replaceChildren();
    });

    function appendUploads(formData, replacements) {
      function visit(editor, path) {
        for (const item of window.ZadachnikBlockEditor.collectFiles(editor)) {
          formData.append(`${path}[${item.index}]`, item.file);
        }
        for (const slot of window.ZadachnikBlockEditor.collectReplacementSlots(editor)) {
          replacements.add(slot);
        }
      }

      for (const section of ["statement", "hint", "solution"]) {
        const editor = root.querySelector(`[data-task-editor][data-field="${section}"]`);
        if (editor) visit(editor, `content.${section}`);
      }
      if (isExtended(scenario)) {
        const criteria = root.querySelector('[data-task-editor][data-field="criteria"]');
        if (criteria) visit(criteria, "content.criteria");
      }
      if (["choice", "matching", "extended"].includes(scenario)) {
        draft.options.forEach((row, index) => {
          visit(row.editor, `content.options[${index}].blocks`);
        });
      }
      if (scenario === "matching") {
        draft.elements.forEach((row, index) => {
          visit(row.editor, `content.elements[${index}].blocks`);
        });
      }
    }

    function showErrors(status, htmlText, message) {
      let heading = "Исправьте ошибки в задании";
      let messages = [];
      if (htmlText) {
        const doc = new DOMParser().parseFromString(htmlText, "text/html");
        const serverBlock = doc.querySelector("[data-task-errors]");
        if (serverBlock) {
          heading = serverBlock.querySelector("strong")?.textContent || heading;
          messages = [...serverBlock.querySelectorAll("li")].map((item) => item.textContent);
        }
      }
      if (!messages.length) {
        messages = [message || (status === 403
          ? "Доступ запрещён или проверка CSRF не прошла. Проверьте вход и права в другой вкладке."
          : "Сохранение не подтверждено. Проверьте список заданий перед повторной отправкой.")];
      }
      let block = root.querySelector(".ta-errors");
      if (!block) {
        block = document.createElement("div");
        block.className = "ta-errors";
        block.setAttribute("role", "alert");
        root.prepend(block);
      }
      const title = document.createElement("strong");
      title.textContent = heading;
      const list = document.createElement("ul");
      messages.forEach((message) => {
        const item = document.createElement("li");
        item.textContent = message;
        list.appendChild(item);
      });
      block.replaceChildren(title, list);
      block.setAttribute("tabindex", "-1");
      block.focus({ preventScroll: true });
      block.scrollIntoView({ block: "start", behavior: "instant" });
    }

    function clearErrors() {
      const block = root.querySelector(".ta-errors");
      if (block) block.remove();
    }

    type.addEventListener("change", () => {
      if (isExtended(scenario)) extendedPoints = points.value;
      openScenario(type.value);
    });
    addOption.addEventListener("click", () => addRow("options"));
    addElement.addEventListener("click", () => addRow("elements"));
    root.addEventListener("task-editor:edit", syncUnloadWarning);
    for (const event of ["input", "change"]) {
      root.addEventListener(event, ({ target }) => {
        if (!target.closest("[data-task-editor]")) syncUnloadWarning();
      });
    }
    form.addEventListener("formdata", ({ formData }) => {
      formData.set("source_text", JSON.stringify(find('[name="source"]').value));
      const replacements = new Set();
      appendUploads(formData, replacements);
      formData.set("replacement_slots", JSON.stringify([...replacements]));
      if (scenario === "matching") {
        formData.set("answer_rows", JSON.stringify({
          options: draft.options.map(serializeRow),
          elements: draft.elements.map((row) => ({
            ...serializeRow(row), allowed: row.allowed, answer: row.answer
          }))
        }));
      } else if (scenario === "choice" || scenario === "extended") {
        formData.set("answer_rows", JSON.stringify({
          options: draft.options.map(serializeRow), answer: draft.answer
        }));
      }
    });

    let submitting = false;
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (submitting || preview.open) return;
      submitting = true;
      const submitter = event.submitter;
      let status = 0;
      let navigating = false;
      let failure;
      let message;
      try {
        const body = new FormData(form, submitter);
        const cookieName = form.dataset.csrfCookie;
        if (cookieName) {
          const cookie = document.cookie.split("; ").find((item) => item.startsWith(`${cookieName}=`));
          if (cookie) body.set("csrfmiddlewaretoken", cookie.slice(cookieName.length + 1));
        }
        form.inert = true;
        sendStatus.textContent = "Задание отправляется…";
        clearErrors();
        root.dispatchEvent(new CustomEvent("task-form:submit-started", { bubbles: true }));
        const action = submitter?.hasAttribute("formaction") ? submitter.formAction : form.action;
        const response = await fetch(action, {
          method: "POST",
          body,
          credentials: "same-origin",
          headers: { Accept: "application/json" },
          redirect: "manual",
        });
        status = response.status;
        const target = await savedLocation(response);
        if (target) {
          window.removeEventListener("beforeunload", warnBeforeUnload);
          window.location.assign(target);
          navigating = true;
          return;
        }
        failure = response.ok || response.type === "opaqueredirect" ? "" : await response.text();
        if (response.type === "opaqueredirect" || response.redirected) {
          message = "Сервер перенаправил запрос. Если сеанс завершился, войдите в другой вкладке, не закрывая редактор.";
        }
      } catch (error) {
        status = 0;
        failure = "";
        message = "Связь прервалась. Сохранение не подтверждено: проверьте список заданий перед повторной отправкой.";
      } finally {
        if (!navigating) {
          submitting = false;
          form.inert = false;
          sendStatus.textContent = "";
          syncUnloadWarning();
          if (failure !== undefined) showErrors(status, failure, message);
          root.dispatchEvent(new CustomEvent("task-form:submitted", { detail: { status } }));
        }
      }
    });

    drafts.set(scenario, {
      options: (initial.options || []).map((row) => makeRow(row, "options")),
      elements: (initial.elements || []).map((row) => makeRow(row, "elements")),
      answer: initial.answer || ""
    });
    openScenario(scenario);
    initialState = editState();
  }

  document.querySelectorAll("[data-task-form]").forEach(init);
})();
