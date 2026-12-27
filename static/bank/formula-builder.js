(function () {
  "use strict";

  const { templates, tabs, brackets, node, encode, decode, issue, missingArgument, powerParens } =
    window.ZadachnikFormula;
  const display = window.ZadachnikDisplay;
  const example = "\\frac{\\sqrt{{x}^{2}+5}}{2x-3}";

  function span(className, ...children) {
    const element = document.createElement("span");
    element.className = className;
    element.append(...children);
    return element;
  }

  function button(label, content, action) {
    const element = document.createElement("button");
    element.type = "button";
    element.title = label;
    element.setAttribute("aria-label", label);
    element.append(content);
    element.addEventListener("click", action);
    return element;
  }

  function builder(dialog, update) {
    const find = selector => dialog.querySelector(selector);
    const source = find("[data-formula-source]");
    const area = find("[data-builder]");
    const info = find("[data-focus-info]");
    const visualButton = find("[data-visual-mode]");
    const sourceButton = find("[data-source-mode]");
    const undo = find("[data-undo]");
    const history = [];
    let draft, active, slots, powers;

    function remember(selection) {
      const input = draft.visual ? active.input : source;
      history.push({
        draft: structuredClone(draft),
        index: slots.indexOf(active),
        start: selection ? selection.start : input.selectionStart,
        end: selection ? selection.end : input.selectionEnd
      });
      if (history.length > 100) history.shift();
      undo.disabled = false;
    }

    function focus(slot = active, start, end = start) {
      if (draft.visual) active = slot;
      const input = draft.visual ? slot.input : source;
      input.focus();
      if (start !== undefined) input.setSelectionRange(start, end);
      else if (draft.visual) input.select();
      else input.setSelectionRange(input.value.length, input.value.length);
    }

    function changed() {
      draft.limit = "";
      draft.raw = encode(draft.tree);
      for (const { field, left, right } of powers) {
        left.hidden = right.hidden = !powerParens(field);
      }
      update();
    }

    function leaf(field, index, label, depth) {
      const input = document.createElement("input");
      input.type = "text";
      input.autocomplete = "off";
      input.spellcheck = false;
      input.setAttribute("aria-label", label);
      input.value = field[index];
      const slot = { input, field, index, depth };
      slots.push(slot);
      function size() {
        const gap = !input.value && field.length > 1;
        input.classList.toggle("te-gap", gap);
        input.tabIndex = gap ? -1 : 0;
        input.style.width = Math.max(1.5, 0.9 + input.value.length * 0.65) + "em";
      }
      size();
      input.addEventListener("focus", () => {
        active = slot;
        info.textContent = `Поле «${label}». Введите значение или выберите шаблон. Tab — следующее поле.`;
      });
      let selection;
      input.addEventListener("beforeinput", () => {
        selection = { start: input.selectionStart, end: input.selectionEnd };
      });
      input.addEventListener("input", () => {
        active = slot;
        remember(selection);
        selection = null;
        field[index] = input.value;
        size();
        changed();
      });
      input.addEventListener("keydown", event => {
        if (event.isComposing || event.shiftKey || event.ctrlKey || event.metaKey || event.altKey) return;
        const at = slots.indexOf(slot);
        if (event.key === "Enter") {
          event.preventDefault();
          const next = slots.slice(at + 1).find(item => item.input.tabIndex === 0);
          if (next) focus(next);
          else find("[data-formula-confirm]").click();
          return;
        }
        if (input.selectionStart !== input.selectionEnd) return;
        const left = input.selectionStart === 0;
        const right = input.selectionEnd === input.value.length;
        if (left && event.key === "ArrowLeft" && at > 0) {
          event.preventDefault();
          focus(slots[at - 1], slots[at - 1].input.value.length);
        } else if (right && event.key === "ArrowRight" && at + 1 < slots.length) {
          event.preventDefault();
          focus(slots[at + 1], 0);
        } else if ((left && event.key === "Backspace" && index > 0) ||
                   (right && event.key === "Delete" && index + 1 < field.length)) {
          event.preventDefault();
          remember();
          const before = event.key === "Backspace" ? index - 2 : index;
          const caret = field[before].length;
          field.splice(before, 3, field[before] + field[before + 2]);
          redraw(field, before, caret);
        }
      });
      return input;
    }

    function row(field, label, depth = 0) {
      const result = span("te-row");
      field.forEach((part, index) => {
        result.append(typeof part === "string" ? leaf(field, index, label, depth) : layout(part, depth + 1));
      });
      return result;
    }

    function layout({ kind, fields }, depth) {
      const children = fields.map((field, i) => row(field,
        kind === "system" ? "Уравнение " + (i + 1) : templates[kind][i + 2], depth));
      const [a, b] = children;
      switch (kind) {
        case "frac": return span("te-fraction", a, b);
        case "pow": {
          const left = span("te-power-paren", "("), right = span("te-power-paren", ")");
          left.hidden = right.hidden = !powerParens(fields[0]);
          powers.push({ field: fields[0], left, right });
          return span("te-script te-pow", span("te-row", left, a, right), b);
        }
        case "sub": return span("te-script te-sub", a, b);
        case "sqrt": return span("te-radical", a);
        case "root": return span("te-script te-root", a, span("te-radical", b));
        case "log": return span("te-row", span("te-script te-sub", span("", "log"), a), "(", b, ")");
        case "system": {
          const add = button("Добавить строку", "+ Строка", () => {
            remember();
            fields.push([""]);
            redraw(fields.at(-1));
          });
          return span("te-system", span("te-equations", ...children, add));
        }
      }
      if (!brackets[kind]) return span("te-row", kind + "(", a, ")");
      const [left, right] = brackets[kind];
      return b ? span("te-row", left, a, ";", b, right) : span("te-row", left, a, right);
    }

    function draw() {
      slots = [];
      powers = [];
      area.replaceChildren(row(draft.tree, "Выражение"));
      active = slots.find(slot => slot.input.tabIndex === 0);
    }

    function redraw(field, index = 0, caret) {
      draw();
      changed();
      focus(slots.find(slot => slot.field === field && slot.index === index), caret);
    }

    function insert(key) {
      // A background document can change activeElement without a focus event.
      active = slots.find(slot => slot.input === document.activeElement) || active;
      const { field, index, input } = active;
      const start = input.selectionStart;
      const end = input.selectionEnd;
      const selected = input.value.slice(start, end);
      remember();
      if (!templates[key]) {
        field[index] = input.value.slice(0, start) + key + input.value.slice(end);
        redraw(field, index, start + key.length);
        return;
      }
      if (active.depth >= display.maxDepth) {
        draft.limit = display.depthError;
        update();
        return;
      }
      const part = node(key);
      if (selected) part.fields[0] = [selected];
      field.splice(index, 1, input.value.slice(0, start), part, input.value.slice(end));
      redraw(part.fields[selected && part.fields.length > 1 ? 1 : 0]);
    }

    const bar = find("[data-tabs]");
    const palette = find("[data-palette]");
    function showTab(label) {
      for (const tab of bar.children) tab.setAttribute("aria-pressed", tab.textContent === label);
      palette.replaceChildren(...tabs[label].map(key => {
        const [title, icon] = templates[key] || [key, key];
        const content = key === "frac" ? span("te-fraction", span("", icon), span("", icon)) : icon;
        const tool = button(title, content, () => insert(key));
        tool.dataset.key = key;
        return tool;
      }));
    }
    for (const label of Object.keys(tabs)) {
      bar.append(button(label, label, () => showTab(label)));
    }
    for (const group of [bar, palette]) {
      group.addEventListener("mousedown", event => event.preventDefault());
    }

    function show() {
      const { visual, raw, tree } = draft;
      visualButton.setAttribute("aria-pressed", visual);
      sourceButton.setAttribute("aria-pressed", !visual);
      find("[data-visual]").hidden = find("[data-history]").hidden = !visual;
      find("[data-manual]").hidden = visual;
      find("[data-manual-note]").hidden = !!tree;
      undo.disabled = !history.length;
      source.value = raw;
      if (visual) draw();
      update();
    }

    function replace(raw) {
      remember();
      draft = { raw, tree: decode(raw), visual: true };
      show();
      focus();
    }

    function restore() {
      const saved = history.pop();
      if (!saved) return;
      draft = saved.draft;
      show();
      focus(slots[saved.index], saved.start, saved.end);
    }

    find("[data-example]").addEventListener("click", () => replace(example));
    find("[data-clear]").addEventListener("click", () => replace(""));
    find("[data-restart]").addEventListener("click", () => replace(""));
    undo.addEventListener("click", restore);
    area.addEventListener("keydown", event => {
      if ((event.ctrlKey || event.metaKey) && event.code === "KeyZ" && !event.shiftKey) {
        event.preventDefault();
        restore();
      }
    });
    sourceButton.addEventListener("click", () => {
      if (!draft.visual) return;
      draft.visual = false;
      draft.fromVisual = true;
      show();
      focus();
    });
    visualButton.addEventListener("click", () => {
      if (draft.visual) return;
      if (draft.tree) {
        draft.visual = true;
        show();
      }
      focus();
    });
    source.addEventListener("input", () => {
      // Manual typing has native undo. After returning to the builder, don't
      // jump over a manual correction to an unrelated earlier visual action.
      history.length = 0;
      draft.limit = "";
      draft.raw = source.value;
      draft.tree = decode(draft.raw);
      find("[data-manual-note]").hidden = !!draft.tree;
      update();
    });

    return {
      open(raw) {
        const tree = decode(raw);
        draft = { raw, tree, visual: !!tree };
        slots = [];
        history.length = 0;
        showTab("Основные");
        show();
      },
      close() {
        draft = active = slots = null;
        history.length = 0;
        source.value = "";
        area.replaceChildren();
      },
      focus,
      get value() { return draft.raw; },
      get error() {
        const complexity = draft.limit || display.complexityError(draft.raw);
        if (complexity) return { message: complexity };
        const problem = draft.tree && issue(draft.tree);
        if (problem) return problem;
        const missing = !draft.visual && missingArgument(draft.raw, draft.fromVisual);
        return missing ? { message: missing } : null;
      },
      markInvalid(error, id) {
        for (const element of dialog.querySelectorAll("[aria-invalid]")) {
          element.removeAttribute("aria-invalid");
          element.removeAttribute("aria-describedby");
        }
        if (!error) return;
        const input = draft.visual
          ? (slots.find(slot => slot.field === error.field && slot.index === error.index) || active).input
          : source;
        input.setAttribute("aria-invalid", "true");
        input.setAttribute("aria-describedby", id);
      }
    };
  }

  window.ZadachnikFormula.builder = builder;
})();
