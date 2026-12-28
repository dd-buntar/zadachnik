(function () {
  "use strict";

  function option(value, label) {
    const node = document.createElement("option");
    node.value = value;
    node.textContent = label;
    return node;
  }

  function init(root) {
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
    const initial = JSON.parse(find('script[type="application/json"]').textContent);
    const drafts = new Map();
    const existingRefs = new Set([...(initial.options || []), ...(initial.elements || [])]
      .map((row) => row.ref));
    let refCounter = 0;
    let scenario = type.value;
    let draft;
    let extendedPoints = isExtended(scenario) ? points.value : "";

    function isExtended(value) {
      return value === "extended" || value === "proof";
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

    function showErrors(status, htmlText) {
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
        messages = status === 0
          ? ["Не удалось отправить форму. Проверьте соединение и повторите попытку."]
          : ["Сервер не принял задание. Исправьте ошибки и повторите отправку."];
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
    form.addEventListener("formdata", ({ formData }) => {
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
      if (submitting) return;
      submitting = true;
      const submitter = event.submitter;
      let status = 0;
      let navigating = false;
      try {
        const body = new FormData(form, submitter);
        if (submitter) submitter.disabled = true;
        const action = submitter?.hasAttribute("formaction") ? submitter.formAction : form.action;
        const response = await fetch(action, {
          method: "POST",
          body,
          credentials: "same-origin",
        });
        status = response.status;
        if (response.redirected) {
          window.location.assign(response.url);
          navigating = true;
          return;
        }
        if (response.ok) {
          clearErrors();
          return;
        }
        showErrors(response.status, await response.text());
      } catch (error) {
        showErrors(0, "");
      } finally {
        if (!navigating) {
          submitting = false;
          if (submitter) submitter.disabled = false;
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
  }

  document.querySelectorAll("[data-task-form]").forEach(init);
})();
