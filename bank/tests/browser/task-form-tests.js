"use strict";

const frame = document.querySelector("iframe");
const results = document.querySelector("#results");
const query = (selector, root = frame.contentDocument) => root.querySelector(selector);
const all = (selector, root = frame.contentDocument) => [...root.querySelectorAll(selector)];
const field = (name) => query(`[name="${name}"]`);
const form = () => query("form");
const rows = (group) => all(`[data-${group}] > .ta-row`);
const blocks = (name) => JSON.parse(query(`[data-field="${name}"] [data-payload]`).value);
const post = () => new frame.contentWindow.FormData(form());
const answers = () => JSON.parse(post().get("answer_rows"));
const preview = () => query("[data-task-preview]");

function showPreview() {
  query("[data-open-preview]").click();
  assert(preview().open, "Предпросмотр не открылся");
  return preview();
}

function closePreview() {
  query("[data-close-preview]", preview()).click();
  assert(!preview().open, "Предпросмотр не закрылся");
}

function assert(ok, message) {
  if (!ok) throw new Error(message);
}

function equal(actual, expected) {
  assert(JSON.stringify(actual) === JSON.stringify(expected),
    `${JSON.stringify(actual)} ≠ ${JSON.stringify(expected)}`);
}

function warnsBeforeUnload(win = frame.contentWindow) {
  const event = new win.Event("beforeunload", { cancelable: true });
  win.dispatchEvent(event);
  return event.defaultPrevented;
}

function navigate(action) {
  return new Promise((resolve) => {
    frame.addEventListener("load", resolve, { once: true });
    action();
  });
}

function open(scenario = "new") {
  return navigate(() => { frame.src = `/task-editor?card=${scenario}`; });
}

function submit(action = () => query('button[type="submit"]').click()) {
  return new Promise((resolve) => {
    const root = query("[data-task-form]");
    const finish = (event) => {
      frame.removeEventListener("load", finish);
      root.removeEventListener("task-form:submitted", finish);
      resolve(event.detail?.status);
    };
    frame.addEventListener("load", finish, { once: true });
    root.addEventListener("task-form:submitted", finish, { once: true });
    action();
  });
}

function set(element, value, event = "change") {
  element.value = value;
  element.dispatchEvent(new frame.contentWindow.Event(event, { bubbles: true }));
}

function editText(node, value) {
  if (query("[data-edit-text]", node)) {
    query("[data-edit-text]", node).click();
  } else {
    query('[data-action="add-text"]', node).click();
  }
  set(query(".te-textarea", node), value, "input");
}

const PNG = {
  red: "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC",
  blue: "iVBORw0KGgoAAAANSUhEUgAAAAIAAAABCAIAAAB7QOjdAAAAD0lEQVR4nGNkYPjPwMAAAAQKAQHOAd3hAAAAAElFTkSuQmCC",
  green: "iVBORw0KGgoAAAANSUhEUgAAAAEAAAACCAIAAAAW4yFwAAAAEElEQVR4nGNgaGBgYmBgAAADEACD65yjTgAAAABJRU5ErkJggg=="
};

function imageFile(name, color) {
  const binary = atob(PNG[color]);
  const bytes = new frame.contentWindow.Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return new frame.contentWindow.File([bytes], name, { type: "image/png" });
}

async function readBytes(file) {
  assert(file, "Файл не передан в FormData");
  return new Promise((resolve, reject) => {
    const reader = new frame.contentWindow.FileReader();
    reader.onload = () => resolve(Array.from(new Uint8Array(reader.result)));
    reader.onerror = () => reject(reader.error);
    reader.readAsArrayBuffer(file);
  });
}

function decodedBytes(color) {
  const binary = atob(PNG[color]);
  return Array.from(binary, (char) => char.charCodeAt(0));
}

async function readAssetBytes(scope) {
  const src = query("img[data-image-source]", scope)?.getAttribute("src");
  assert(src, "Сохранённый рисунок не показан из источника карточки");
  const response = await fetch(new URL(src, frame.contentWindow.location.href));
  assert(response.ok, `Источник сохранённого рисунка недоступен: ${src}`);
  return Array.from(new Uint8Array(await response.arrayBuffer()));
}

function statementImages() {
  return all(".te-image-placeholder", editorRoot("statement"));
}

async function waitForImage(img) {
  if (img.complete) return;
  await new Promise((resolve) => {
    img.addEventListener("load", resolve, { once: true });
    img.addEventListener("error", resolve, { once: true });
  });
}

function editorRoot(name) {
  return query(`[data-task-editor][data-field="${name}"]`);
}

function imageBlocks(scope) {
  return all(".te-block--image", scope);
}

function selectImage(block, file) {
  const input = query("[data-image-input]", block);
  const transfer = new frame.contentWindow.DataTransfer();
  transfer.items.add(file);
  input.files = transfer.files;
  input.dispatchEvent(new frame.contentWindow.Event("change", { bubbles: true }));
}

function setImageAlt(block, value) {
  set(query(".te-alt-input", block), value, "input");
}

function uploadedFiles(formData = post()) {
  return [...formData.entries()].filter(([, value]) =>
    value instanceof frame.contentWindow.File);
}

const cases = {
  "Отказы сохранения оставляют документ, многострочный источник, ключ и рисунок": async () => {
    await open();
    const win = frame.contentWindow;
    const doc = frame.contentDocument;
    const statement = editorRoot("statement");
    query('[data-action="add-image"]', statement).click();
    selectImage(imageBlocks(statement)[0], imageFile("retry.png", "blue"));
    set(field("source"), "FIPI\n2026", "input");
    set(field("numeric_answer"), "0,5", "input");
    const ack = (content) => new win.Response(JSON.stringify(content), {
      headers: { "Content-Type": "application/json" },
    });
    const replies = [
      () => ({ status: 0, ok: false, type: "opaqueredirect" }),
      () => new win.Response("<html>Вход</html>", { headers: { "Content-Type": "text/html" } }),
      () => new win.Response("{", { headers: { "Content-Type": "application/json" } }),
      () => ack({ saved: true }),
      () => ack({ saved: true, location: "//example.invalid/" }),
      () => ack({ saved: true, location: "/\\example.invalid/" }),
      ...[403, 409, 422, 500].map((status) => () => new win.Response(
        '<div data-task-errors><ul><li>Отказ сервера</li></ul></div>', { status }
      )),
      () => { throw new win.TypeError("Connection lost"); },
    ];
    const originalFetch = win.fetch;
    try {
      for (const reply of replies) {
        win.fetch = async () => reply();
        await submit();
        equal(frame.contentDocument === doc, true);
        equal(field("source").value, "FIPI\n2026");
        equal(field("numeric_answer").value, "0,5");
        equal(query("[data-image-input]").files[0].name, "retry.png");
        equal(warnsBeforeUnload(), true);
        equal(form().inert, false);
        assert(query(".ta-errors")?.textContent.trim(), "Нет сообщения об ошибке");
      }
    } finally {
      win.fetch = originalFetch;
    }
    set(field("grade"), "10");
    equal(await submit(), 422);
    equal(field("source").value, "FIPI\n2026");
    set(field("grade"), "9");
    await submit();
    equal(field("source").value, "FIPI\n2026");
    equal(warnsBeforeUnload(), false);
    set(field("difficulty"), "3");
    await submit();
    equal(field("source").value, "FIPI\n2026");
  },

  "Несохранённые изменения: новая форма, открытая карточка и предпросмотр не предупреждают": async () => {
    for (const scenario of ["new", "number", "choice", "matching", "extended", "proof"]) {
      await open(scenario);
      equal(warnsBeforeUnload(), false);
      const statement = editorRoot("statement");
      query('[data-action="toggle-blocks"]', statement).click();
      query('[data-action="toggle-blocks"]', statement).click();
      const dialog = showPreview();
      const trial = query("input, select", dialog);
      if (trial?.type === "text") set(trial, "123", "input");
      else if (trial?.tagName === "SELECT") set(trial, trial.options[1].value);
      else trial?.click();
      closePreview();
      equal(warnsBeforeUnload(), false);
    }
  },

  "Несохранённые изменения: поля, тип и правильные ответы": async () => {
    await open("number");
    const source = field("source");
    const original = source.value;
    set(source, "Новый источник", "input");
    equal(warnsBeforeUnload(), true);
    set(source, original, "input");
    equal(warnsBeforeUnload(), false);
    set(field("task_type"), "extended");
    equal(warnsBeforeUnload(), true);
    set(field("task_type"), "number");
    equal(warnsBeforeUnload(), false);
    set(field("numeric_answer"), "1", "input");
    equal(warnsBeforeUnload(), true);

    for (const scenario of ["choice", "extended"]) {
      await open(scenario);
      const radios = all('[data-correct-choice] input');
      const originalAnswer = radios.find((radio) => radio.checked);
      radios.find((radio) => !radio.checked).click();
      equal(warnsBeforeUnload(), true);
      originalAnswer.click();
      equal(warnsBeforeUnload(), false);
    }

    await open("matching");
    const answer = query("[data-match-answer]");
    const originalAnswer = answer.value;
    set(answer, [...answer.options].find(({ value }) => value && value !== originalAnswer).value);
    equal(warnsBeforeUnload(), true);
    set(answer, originalAnswer);
    equal(warnsBeforeUnload(), false);
    query('[data-allowed] input[type="checkbox"]').click();
    equal(warnsBeforeUnload(), true);
  },

  "Несохранённые изменения: черновик формулы, отмена и применение": async () => {
    await open("number");
    const statement = editorRoot("statement");
    function openFormula() {
      query("[data-edit-formula]", statement).click();
      return query("[data-formula-dialog]", statement);
    }
    let dialog = openFormula();
    equal(warnsBeforeUnload(), false);
    query("[data-example]", dialog).click();
    equal(warnsBeforeUnload(), true);
    query("[data-formula-cancel]", dialog).click();
    equal(warnsBeforeUnload(), false);

    dialog = openFormula();
    query("[data-source-mode]", dialog).click();
    equal(warnsBeforeUnload(), false);
    set(query("[data-formula-source]", dialog), "\\frac{1}{5}", "input");
    equal(warnsBeforeUnload(), true);
    query("[data-formula-confirm]", dialog).click();
    equal(blocks("statement").find((block) => block.type === "latex").value, "\\frac{1}{5}");
    equal(warnsBeforeUnload(), true);
  },

  "Несохранённые изменения: добавление, перестановка и удаление блоков и строк": async () => {
    await open("number");
    const statement = editorRoot("statement");
    query('[data-action="add-text"]', statement).click();
    equal(warnsBeforeUnload(), true);
    all('[data-op="del"]', statement).at(-1).click();
    equal(warnsBeforeUnload(), false);
    all('[data-op="up"]', statement)[1].click();
    equal(warnsBeforeUnload(), true);
    all('[data-op="down"]', statement)[0].click();
    equal(warnsBeforeUnload(), false);
    all('[data-op="del"]', statement)[0].click();
    equal(warnsBeforeUnload(), true);

    await open("matching");
    query("[data-add-element]").click();
    equal(warnsBeforeUnload(), true);
    query("[data-remove]", rows("elements").at(-1)).click();
    equal(warnsBeforeUnload(), false);
  },

  "Несохранённые изменения: загрузка, замена без изменения JSON и удаление рисунка": async () => {
    await open();
    const statement = editorRoot("statement");
    query('[data-action="add-image"]', statement).click();
    selectImage(imageBlocks(statement)[0], imageFile("new.png", "red"));
    equal(warnsBeforeUnload(), true);
    query('[data-op="del"]', statement).click();
    equal(warnsBeforeUnload(), false);

    await open("proof");
    const proof = editorRoot("statement");
    const before = blocks("statement");
    query('[data-action="toggle-blocks"]', proof).click();
    equal(warnsBeforeUnload(), false);
    selectImage(imageBlocks(proof)[0], imageFile("replacement.png", "blue"));
    equal(blocks("statement"), before);
    equal(warnsBeforeUnload(), true);

    await open("proof");
    const reopened = editorRoot("statement");
    query('[data-action="toggle-blocks"]', reopened).click();
    query('[data-op="del"]', imageBlocks(reopened)[0]).click();
    equal(warnsBeforeUnload(), true);
  },

  "Предпросмотр пяти сценариев: ученические поля без авторского ключа": async () => {
    for (const scenario of ["number", "choice", "matching", "extended", "proof"]) {
      await open(scenario);
      if (scenario === "number") set(field("numeric_answer"), "987654321,123", "input");
      if (scenario === "matching") {
        const state = answers();
        const wrongIndex = state.options.findIndex((row) => row.ref !== state.elements[0].answer);
        all('[type="checkbox"]', rows("matching-rules")[0])[wrongIndex].click();
      }
      editText(editorRoot("solution"), "PRIVATE_SOLUTION_934");
      if (["proof", "extended"].includes(scenario)) {
        editText(editorRoot("criteria"), "PRIVATE_CRITERIA_715");
      }
      const state = answers();
      const number = field("numeric_answer").value;
      const keyMarkers = [number, ...(state?.options || []).map((row) => row.ref),
        ...(state?.elements || []).map((row) => row.ref)].filter(Boolean);
      if (scenario === "choice" || scenario === "extended") {
        assert(keyMarkers.includes(state.answer), "Демонстрационная карточка без ключа");
      }
      const dialog = showPreview();
      assert(dialog.textContent.includes(blocks("statement")[0].value), "Условие не показано");
      for (const marker of [...keyMarkers, "PRIVATE_SOLUTION_934", "PRIVATE_CRITERIA_715",
        "numeric_answer", "answer_rows", "correct_option",
        "data-match-answer", "data-image-slot", "storage_key", "csrfmiddlewaretoken"]) {
        assert(!dialog.outerHTML.includes(marker), `В разметку ${scenario} попало ${marker}`);
      }
      assert(!query("script, template, [type=hidden], [checked], [selected]", dialog),
        "В предпросмотр передано скрытое состояние или предвыбран ответ");
      const inputs = all("input, select", dialog);
      equal(inputs.map((input) => input.form), inputs.map(() => null));
      if (scenario === "number") {
        equal(inputs.map((input) => [input.type, input.inputMode, input.value]), [["text", "decimal", ""]]);
        set(inputs[0], "14,5", "input");
      } else if (scenario === "matching") {
        equal(inputs.length, state.elements.length);
        inputs.forEach((select, index) => {
          equal(select.tagName, "SELECT");
          equal(select.value, "");
          equal([...select.options].map((item) => item.value), ["",
            ...state.options.flatMap((row, position) =>
              state.elements[index].allowed.includes(row.ref) ? [String(position + 1)] : [])]);
          set(select, select.options[1].value);
        });
      } else if (scenario === "proof") {
        equal(inputs.map((input) => [input.type, input.checked]), [["checkbox", false]]);
        assert(dialog.textContent.includes("Закончил решение"), "Нет отметки о завершении доказательства");
        inputs[0].click();
      } else {
        equal(inputs.map((input) => [input.type, input.checked]),
          state.options.map(() => ["radio", false]));
        if (scenario === "extended") assert(dialog.textContent.includes("комбинацию"), "Нет пояснения");
        inputs[0].click();
        inputs[1].click();
        equal(inputs.filter((input) => input.checked).length, 1);
      }
      closePreview();
      equal(answers(), state);
      equal(field("numeric_answer").value, number);
    }
  },

  "Текущий предпросмотр: пробелы, абзацы, формула и порядок новых и сохранённых рисунков": async () => {
    await open("proof");
    const url = frame.contentWindow.location.href;
    const statement = editorRoot("statement");
    editText(statement, "  Новое условие\n\nАбзац  ");
    query("[data-edit-formula]", statement).click();
    query("[data-source-mode]", statement).click();
    set(query("[data-formula-source]", statement), "\\sqrt{123}", "input");
    query("[data-placement-display]", statement).click();
    query("[data-formula-confirm]", statement).click();
    query('[data-action="add-image"]', statement).click();
    const newImage = imageBlocks(statement).at(-1);
    selectImage(newImage, imageFile("new-preview.png", "blue"));
    query('[data-op="up"]', newImage).click();
    query('[data-op="up"]', imageBlocks(statement)[1]).click();
    const latestText = query(".te-textarea", statement);
    latestText.focus();
    set(latestText, "  Последний ввод\n\nАбзац  ", "input");
    const version = blocks("statement");
    let dialog = showPreview();
    const mixed = query(".task-blocks", dialog);
    equal([...mixed.children].map((item) => item.tagName), ["SPAN", "DIV", "SPAN", "FIGURE", "FIGURE", "SPAN"]);
    equal(query(".task-text", mixed).textContent, latestText.value);
    const formula = query('[data-display="true"]', mixed);
    equal(formula?.dataset.latex, "\\sqrt{123}");
    assert(query(".katex-display", formula), "Не показана новая формула на отдельной строке");
    const images = all("img", mixed);
    for (const image of images) await waitForImage(image);
    equal(images.map((image) => image.naturalWidth), [2, 96]);
    equal(images.map((image) => image.alt), ["", "Равнобедренный треугольник ABC с медианой AM"]);
    assert(!query("figcaption", mixed), "Рисунок получил видимую подпись");
    closePreview();
    equal(blocks("statement"), version);
    assert(latestText === query(".te-textarea", statement), "Редактор был пересоздан");
    latestText.focus();
    set(latestText, "  Ещё одна правка\n\nТекст  ", "input");
    dialog = showPreview();
    equal(query(".task-text", dialog).textContent, latestText.value);
    closePreview();
    equal(frame.contentWindow.location.href, url);
    equal(uploadedFiles().map(([, file]) => file.name), ["new-preview.png"]);
    const unedited = await (await fetch(url)).text();
    assert(!unedited.includes("Ещё одна правка"), "Предпросмотр изменил исходную карточку");

    await open();
    dialog = showPreview();
    assert(dialog.textContent.includes("Условие пока не заполнено.") && query('input[type="text"]', dialog),
      "Пустая карточка не открылась в предпросмотре");
    closePreview();
  },

  "Выбор и комбинация: содержимое рядом с радио, формулы и рисунок без подписи выбираются щелчком": async () => {
    for (const scenario of ["choice", "extended"]) {
      await open(scenario);
      query("[data-add-option]").click();
      const last = rows("options").at(-1);
      query('[data-action="add-image"]', last).click();
      selectImage(imageBlocks(last)[0], imageFile("option.png", "blue"));
      const key = answers();
      const dialog = showPreview();
      const choices = all(".ta-preview-choice", dialog);
      assert(!/Вариант \d/.test(dialog.textContent), "Осталась видимая подпись варианта");
      const radios = all('input[type="radio"]', dialog);
      equal(new Set(radios.map((radio) => radio.name)).size, 1);
      const first = choices[0];
      const content = query(".task-blocks", first);
      assert(radios[0].getBoundingClientRect().right < content.getBoundingClientRect().left,
        "Переключатель должен быть слева от блоков ответа");
      const name = query(`#${radios[0].getAttribute("aria-labelledby")}`, dialog);
      assert(name === content && name.textContent.trim(), "Нет имени из содержимого ответа");
      query(".katex", first).click();
      assert(radios[0].checked && frame.contentDocument.activeElement === radios[0],
        "Щелчок по формуле не выбрал и не сфокусировал радио");
      if (scenario === "extended") {
        const text = query(".task-text", choices[1]);
        assert(text && query(".katex", choices[1]), "Потеряны блоки комбинации");
        text.click();
        assert(radios[1].checked && !radios[0].checked, "Щелчок по тексту не сменил ответ");
      }
      const image = query("img", choices.at(-1));
      await waitForImage(image);
      assert(image.naturalWidth > 0 && image.alt === "", "Нет рисунка с пустым alt");
      assert(radios.at(-1).getAttribute("aria-label"), "Нет доступного имени для рисунка без подписи");
      image.click();
      equal(radios.map((radio) => radio.checked), radios.map((radio) => radio === radios.at(-1)));
      closePreview();
      equal(answers(), key);
      assert(all('input[type="radio"]', showPreview()).every((radio) => !radio.checked),
        "Пробный выбор сохранился после закрытия");
      closePreview();
    }
  },

  "Соответствие: буквы, компактная таблица и номера allowed после перестановки": async () => {
    await open("matching");
    const original = answers();
    equal(original.elements[0].answer, original.options[1].ref);
    all('input[type="checkbox"]', rows("matching-rules")[0])[0].click();
    const restricted = answers().elements;

    function checkTable(numbers) {
      const dialog = showPreview();
      const sections = all("fieldset", dialog);
      equal(sections.slice(-3).map((section) => query("legend", section).textContent),
        ["Установите соответствие", "Варианты ответа", "Ответ"]);
      equal(all(".ta-preview-match-item > span", sections.at(-3)).map((item) => item.textContent),
        ["А)", "Б)", "В)"]);
      equal(all(".ta-preview-match-item > span", sections.at(-2)).map((item) => item.textContent),
        ["1)", "2)", "3)"]);
      const table = query("table", dialog);
      const headings = all("th", table);
      equal(headings.map((item) => item.textContent), ["А", "Б", "В"]);
      const selects = all("td > select", table);
      equal(selects.length, headings.length);
      selects.forEach((select, index) => {
        equal(select.getAttribute("aria-labelledby"), headings[index].id);
        equal(select.value, "");
        equal([...select.options].map((item) => [item.value, item.textContent]),
          (index === 0 ? ["", ...numbers] : ["", "1", "2", "3"]).map((number) => [number, number]));
      });
      assert(!/Вариант \d|Ответ для элемента|Выберите вариант/.test(dialog.textContent),
        "Остались служебные подписи");
      set(selects[0], numbers[0]);
      closePreview();
    }

    checkTable(["2", "3"]);
    query("[data-down]", rows("options")[0]).click();
    equal(answers().options[0].ref, original.elements[0].answer);
    equal(answers().elements, restricted);
    checkTable(["1", "3"]);
    equal(answers().elements, restricted);
    equal(query("select", rows("matching-rules")[0]).value, original.elements[0].answer);

    try {
      frame.width = "360";
      for (let count = 0; count < 5; count += 1) query("[data-add-element]").click();
      const dialog = showPreview();
      const scroll = query(".ta-preview-match-scroll", dialog);
      equal(all("table select", dialog).length, 8);
      equal(all("th", scroll).at(-1).textContent, "Ж");
      assert(scroll.scrollWidth > scroll.clientWidth && dialog.scrollWidth === dialog.clientWidth,
        "На узком экране должна прокручиваться таблица, а не весь диалог");
      closePreview();
    } finally {
      frame.width = "1000";
    }
  },

  "F-04: настоящая отправка блокирует правки и повтор до перехода": async () => {
    await open("number");
    const source = field("source");
    set(source, "Источник на момент отправки", "input");
    const statement = editorRoot("statement");
    editText(statement, "  Условие на момент отправки\n\nАбзац  ");
    const textarea = query(".te-textarea", statement);
    const expected = blocks("statement");
    const page = frame.contentWindow;
    const doc = frame.contentDocument;
    const originalFetch = page.fetch;
    let responsePending;
    const arrived = new Promise((resolve) => { responsePending = resolve; });
    let release;
    const gate = new Promise((resolve) => { release = resolve; });
    let calls = 0;
    page.fetch = async (...args) => {
      calls += 1;
      try {
        const response = await originalFetch(...args);
        responsePending(response);
        await gate;
        return response;
      } catch (error) {
        responsePending(null);
        throw error;
      }
    };
    source.focus();
    const result = submit(() => form().requestSubmit(query('button[type="submit"]')));
    try {
      const response = await arrived;
      assert(response?.ok && !response.redirected, "Сервер не подтвердил реальную отправку");
      const acknowledgement = await response.clone().json();
      assert(acknowledgement.saved === true && acknowledgement.location.startsWith("/task-editor?card="),
        "Нет явного подтверждения записи карточки");
      assert(form().inert && query(".ta-send-status").checkVisibility() &&
        query(".ta-send-status").textContent.includes("отправляется"), "Нет блокировки или статуса");
      for (const control of [source, textarea, query('[data-action="add-image"]', statement)]) {
        control.focus();
        assert(doc.activeElement !== control, "Доступен фокус в заблокированной форме");
      }
      doc.execCommand("insertText", false, " лишний ввод");
      equal(source.value, "Источник на момент отправки");
      equal(blocks("statement"), expected);
      form().requestSubmit();
      equal(calls, 1);
    } finally {
      release();
      await result;
    }
    assert(query("[data-reopened]"), "Карточка не открылась после отправки");
    await navigate(() => frame.contentWindow.location.reload());
    equal(field("source").value, "Источник на момент отправки");
    equal(blocks("statement"), expected);
  },

  "F-04: сетевая ошибка возвращает доступ и сохраняет выбранный файл для повтора": async () => {
    await open("number");
    const statement = editorRoot("statement");
    query('[data-action="add-image"]', statement).click();
    const image = imageBlocks(statement)[0];
    selectImage(image, imageFile("retry.png", "blue"));
    const page = frame.contentWindow;
    const originalFetch = page.fetch;
    let reject;
    page.fetch = () => new Promise((_, fail) => { reject = fail; });
    const pending = submit();
    try {
      assert(form().inert, "Форма не заблокирована во время запроса");
    } finally {
      reject(new page.TypeError("Network error"));
      page.fetch = originalFetch;
    }
    equal(await pending, 0);
    assert(!form().inert && !query(".ta-send-status").textContent, "Блокировка осталась после сбоя");
    const error = query(".ta-errors");
    assert(error?.textContent.includes("Сохранение не подтверждено") &&
      frame.contentDocument.activeElement === error, "Нет сфокусированного сообщения о сети");
    equal(query("[data-image-input]", image).files[0].name, "retry.png");
    field("source").focus();
    equal(frame.contentDocument.activeElement === field("source"), true);
    await submit();
    assert(query("[data-reopened]"), "Повторная отправка не прошла");
    equal(await readAssetBytes(statementImages()[0]), decodedBytes("blue"));
  },

  "Пять демонстрационных карточек проходят TaskEditor и открываются снова": async () => {
    for (const scenario of ["number", "choice", "matching", "extended", "proof"]) {
      await open(scenario);
      const statement = blocks("statement");
      const expectedRows = answers();
      equal(field("task_type").value, scenario);
      if (scenario === "proof") {
        assert(!query("[data-options]").closest("fieldset").checkVisibility(), "Видны варианты доказательства");
        assert(!field("numeric_answer").checkVisibility(), "Виден числовой ответ доказательства");
        assert(!post().has("answer_rows"), "Передались варианты или ключ доказательства");
      }
      await submit();
      assert(query("[data-reopened]"), `Карточка ${scenario} не прошла проверку`);
      equal(blocks("statement"), statement);
      equal(answers(), expectedRows);
      equal(field("max_points").value, ["extended", "proof"].includes(scenario) ? "2" : "1");
    }
  },

  "Число: E05, точность, ошибка и повторное открытие новой карточки": async () => {
    await open();
    editText(query('[data-field="statement"]'), "Вычислите точное значение.");
    set(field("numeric_answer"), "0.5");
    await submit();
    assert(query(".ta-errors")?.textContent.includes("десятичной запятой"), "Не показана ошибка E05");
    equal(field("numeric_answer").value, "0.5");
    equal(blocks("statement")[0].value, "Вычислите точное значение.");
    set(field("numeric_answer"), " +0009007199254740993,0000001 ");
    await submit();
    assert(query("[data-reopened]"), "Число не прошло проверку");
    equal(field("numeric_answer").value, "9007199254740993,0000001");
  },

  "Новый выбор: явная отметка, текст и формула, перестановка и серверные ID": async () => {
    await open();
    editText(query('[data-field="statement"]'), "Выберите выражение.");
    set(field("task_type"), "choice");
    query("[data-add-option]").click();
    set(query(".te-textarea", rows("options")[0]), "  Первый вариант  ", "input");
    query('[data-action="add-formula"]', rows("options")[0]).click();
    query("[data-source-mode]", rows("options")[0]).click();
    set(query("[data-formula-source]", rows("options")[0]), "2^2", "input");
    assert(!query("[data-formula-confirm]", rows("options")[0]).disabled, "Формула не принята");
    query("[data-formula-confirm]", rows("options")[0]).click();
    query("[data-add-option]").click();
    set(query(".te-textarea", rows("options")[1]), "Второй вариант", "input");
    assert(!query('input[name="correct_option"]:checked'), "Новый вариант был выбран автоматически");
    equal(answers().answer, "");
    query("[data-correct-choice] input", rows("options")[0]).click();
    const selected = answers().options[0];
    query("[data-down]", rows("options")[0]).click();
    equal(answers().options[1], selected);
    equal(answers().answer, selected.ref);
    equal(selected.blocks, [
      { type: "text", value: "  Первый вариант  " },
      { type: "latex", value: "2^2", display: false }
    ]);
    await submit();
    assert(query("[data-reopened]"), "Новая карточка не открылась");
    const reopened = answers();
    assert(reopened.answer !== selected.ref && reopened.options[1].ref === reopened.answer,
      "Сервер не назначил постоянный идентификатор правильному варианту");
    equal(reopened.options[1].blocks, selected.blocks);
    assert(query(".katex", rows("options")[1]), "Не отрисована формула повторно открытого варианта");
  },

  "P3-02: удаление правильного варианта и повтор после другой ошибки": async () => {
    await open("choice");
    const selected = query('input[name="correct_option"]:checked');
    query("[data-remove]", selected.closest(".ta-row")).click();
    assert(query("[data-single-warning]").checkVisibility(), "Нет предупреждения о правильном ответе");
    equal(answers().answer, "");
    set(field("grade"), "10");
    await submit();
    equal(field("grade").value, "10");
    equal(answers().answer, "");
    assert(!query('input[name="correct_option"]:checked'), "Ключ восстановился после ошибки");
    set(field("grade"), "9");
    await submit();
    assert(query(".ta-errors")?.textContent.includes("Правильный ответ"), "Пустой ответ прошёл серверную проверку");
    query("[data-correct-choice] input", rows("options")[0]).click();
    await submit();
    assert(query("[data-reopened]"), "Явно выбранный ответ не принят");
  },

  "P3-02: развёрнутая задача не назначает ключ при повторном добавлении варианта": async () => {
    await open("extended");
    const before = answers();
    const index = before.options.findIndex((row) => row.ref === before.answer);
    query("[data-remove]", rows("options")[index]).click();
    set(field("grade"), "10");
    equal(await submit(), 422);
    assert(query(".ta-errors")?.textContent.includes("Класс"), "Не показана ошибка класса");
    query("[data-add-option]").click();
    set(query(".te-textarea", rows("options").at(-1)), "Возвращённая комбинация", "input");
    showPreview();
    closePreview();
    equal(answers().answer, "");
    assert(!query('input[name="correct_option"]:checked'), "Ключ назначился без действия автора");
    set(field("grade"), "9");
    equal(await submit(), 422);
    assert(query(".ta-errors")?.textContent.includes("Правильный ответ"), "Сервер принял пустой ключ");
  },

  "Соответствие: allowed, повтор значения, перестановка и P3-02": async () => {
    await open("matching");
    const before = answers();
    query("[data-down]", rows("options")[0]).click();
    query("[data-down]", rows("elements")[0]).click();
    equal(answers().elements, [before.elements[1], before.elements[0], before.elements[2]]);
    const allowed = answers().elements[0].allowed;
    query("[data-add-option]").click();
    set(query(".te-textarea", rows("options").at(-1)), "6", "input");
    equal(answers().elements[0].allowed, allowed);
    query("[data-add-element]").click();
    equal(answers().elements.at(-1).allowed, answers().options.map((row) => row.ref));
    equal(answers().elements.at(-1).answer, "");
    query("[data-remove]", rows("elements").at(-1)).click();
    let rule = rows("matching-rules")[0];
    const correct = answers().elements[0].answer;
    const index = answers().options.findIndex((row) => row.ref === correct);
    const checkbox = all('[type="checkbox"]', rule)[index];
    checkbox.click();
    equal(answers().elements[0].answer, "");
    assert(!all("option", rule).some((item) => item.value === correct), "Можно выбрать запрещённый ответ");
    assert(query("[data-match-warning]", rule).checkVisibility(), "Нет предупреждения");
    set(field("grade"), "10");
    equal(await submit(), 422);
    assert(!answers().elements[0].allowed.includes(correct), "Ограничение потерялось после ошибки");
    checkbox.click();
    equal(query("select", rule).value, "");
    equal(answers().elements[0].answer, "");
    equal(answers().elements[0].blocks, before.elements[1].blocks);
    set(field("grade"), "9");
    rule = rows("matching-rules")[0];
    set(query("select", rule), answers().elements[1].answer);
    equal(answers().elements[0].answer, answers().elements[1].answer);
    await submit();
    assert(query("[data-reopened]"), "Повтор правильного варианта не принят");
    const selected = answers().elements[0].answer;
    const optionIndex = answers().options.findIndex((row) => row.ref === selected);
    query("[data-remove]", rows("options")[optionIndex]).click();
    for (const element of answers().elements.slice(0, 2)) {
      equal(element.answer, "");
      assert(!element.allowed.includes(selected), "Удалённый вариант остался допустимым");
    }
    await submit();
    assert(query(".ta-errors"), "Сервер принял соответствие без правильного ответа");
  },

  "Переключение типов: общие блоки, критерии, баллы и изоляция ключей": async () => {
    await open("extended");
    const shared = ["statement", "hint", "solution"].map(blocks);
    const criteria = blocks("criteria");
    const key = answers().answer;
    set(field("max_points"), "3");
    set(field("task_type"), "choice");
    equal(answers(), { options: [], answer: "" });
    equal(field("max_points").value, "1");
    assert(!post().has("criteria"), "Критерии передались в тестовое задание");
    set(field("task_type"), "number");
    equal(field("numeric_answer").value, "");
    set(field("numeric_answer"), "0,5");
    set(field("task_type"), "extended");
    equal(answers().answer, key);
    set(field("task_type"), "proof");
    equal(field("max_points").value, "3");
    equal(JSON.parse(post().get("criteria")), criteria);
    assert(!post().has("answer_rows") && !post().has("numeric_answer"), "Доказательство передаёт ответ");
    equal(["statement", "hint", "solution"].map(blocks), shared);
    await submit();
    assert(query("[data-reopened]"), "Доказательство не прошло проверку");
    equal(field("task_type").value, "proof");
    equal(["statement", "hint", "solution"].map(blocks), shared);
    equal(blocks("criteria"), criteria);
  },

  "P3-03: неактивные сценарии не отправляют файлы, а черновик сохраняет выбор": async () => {
    await open("extended");
    query('[data-action="add-image"]', editorRoot("criteria")).click();
    let criteriaImage = query(".te-block--image", editorRoot("criteria"));
    setImageAlt(criteriaImage, "Критерий с рисунком");
    selectImage(criteriaImage, imageFile("criterion.png", "red"));
    const criteriaIndex = blocks("criteria").findIndex((block) => block.type === "image");
    let formData = post();
    equal(await readBytes(formData.get(`content.criteria[${criteriaIndex}]`)), decodedBytes("red"));
    equal(uploadedFiles(formData).map(([, file]) => file.name), ["criterion.png"]);

    set(field("task_type"), "choice");
    equal(uploadedFiles(post()).length, 0, "Файл критериев отправлен в выбор");
    query("[data-add-option]").click();
    const option = rows("options")[0];
    query('[data-action="add-text"]', option).click();
    set(query(".te-textarea", option), "Вариант с рисунком", "input");
    query('[data-action="add-image"]', option).click();
    const optionImage = query(".te-block--image", option);
    setImageAlt(optionImage, "Рисунок варианта");
    selectImage(optionImage, imageFile("option.png", "blue"));
    formData = post();
    equal(await readBytes(formData.get("content.options[0].blocks[1]")), decodedBytes("blue"));
    equal(uploadedFiles(formData).map(([, file]) => file.name), ["option.png"]);

    set(field("task_type"), "matching");
    equal(uploadedFiles(post()).length, 0, "Файл выбора отправлен в соответствие");
    set(field("task_type"), "choice");
    equal(rows("options").length, 1);
    const restoredOption = query(".te-block--image", rows("options")[0]);
    equal(query(".te-alt-input", restoredOption).value, "Рисунок варианта");
    assert(query("img[data-image-preview]", restoredOption),
      "Черновик варианта потерял предпросмотр рисунка");
    formData = post();
    equal(await readBytes(formData.get("content.options[0].blocks[1]")), decodedBytes("blue"));

    set(field("task_type"), "extended");
    criteriaImage = query(".te-block--image", editorRoot("criteria"));
    equal(query(".te-alt-input", criteriaImage).value, "Критерий с рисунком");
    assert(query("img[data-image-preview]", criteriaImage),
      "Черновик критериев потерял предпросмотр рисунка");
    formData = post();
    equal(uploadedFiles(formData).map(([, file]) => file.name), ["criterion.png"]);
    equal(await readBytes(formData.get(`content.criteria[${criteriaIndex}]`)), decodedBytes("red"));
  },

  "P3-03: одинаковые имена файлов, привязка к блоку, перестановка, удаление и новая карточка": async () => {
    await open();
    const statement = editorRoot("statement");
    query('[data-action="add-image"]', statement).click();
    query('[data-action="add-image"]', statement).click();
    query('[data-action="add-image"]', statement).click();
    let images = imageBlocks(statement);
    equal(images.length, 3);
    ["Первый", "Второй", "Третий"].forEach((alt, index) => setImageAlt(images[index], alt));
    selectImage(images[0], imageFile("figure.png", "red"));
    selectImage(images[1], imageFile("figure.png", "blue"));
    selectImage(images[2], imageFile("figure.png", "green"));

    images = imageBlocks(statement);
    assert(images.every((block) => query("img[data-image-preview]", block)),
      "Нет локального предпросмотра выбранного файла");
    assert(images.every((block) =>
      query(".te-image-placeholder", block).dataset.imageState === "selected"),
      "Выбранный файл не отражён как выбранный");
    let formData = post();
    equal(blocks("statement").map((block) => block.alt), ["Первый", "Второй", "Третий"]);
    equal(await readBytes(formData.get("content.statement[0]")), decodedBytes("red"));
    equal(await readBytes(formData.get("content.statement[1]")), decodedBytes("blue"));
    equal(await readBytes(formData.get("content.statement[2]")), decodedBytes("green"));
    equal(formData.getAll("content.statement[0]").length, 1);

    query('[data-op="up"]', imageBlocks(statement)[2]).click();
    equal(blocks("statement").map((block) => block.alt), ["Первый", "Третий", "Второй"]);
    formData = post();
    equal(await readBytes(formData.get("content.statement[0]")), decodedBytes("red"));
    equal(await readBytes(formData.get("content.statement[1]")), decodedBytes("green"));
    equal(await readBytes(formData.get("content.statement[2]")), decodedBytes("blue"));
    assert(imageBlocks(statement).every((block) => query("img[data-image-preview]", block)),
      "Предпросмотр потерян после перестановки блоков");

    query('[data-op="del"]', imageBlocks(statement)[1]).click();
    equal(blocks("statement").map((block) => block.alt), ["Первый", "Второй"]);
    formData = post();
    equal(await readBytes(formData.get("content.statement[0]")), decodedBytes("red"));
    equal(await readBytes(formData.get("content.statement[1]")), decodedBytes("blue"));
    assert(formData.get("content.statement[2]") === null, "Удалённый файл остался в отправке");
    equal(uploadedFiles(formData).length, 2);

    query('[data-action="add-text"]', statement).click();
    set(query(".te-textarea", statement), "Условие", "input");
    set(field("numeric_answer"), "0,5");
    equal(blocks("statement").map((block) => block.type), ["image", "image", "text"]);
    formData = post();
    equal(await readBytes(formData.get("content.statement[0]")), decodedBytes("red"));
    equal(await readBytes(formData.get("content.statement[1]")), decodedBytes("blue"));
    assert(formData.get("content.statement[2]") === null,
      "Файл отправлен на место текстового блока");
    equal(uploadedFiles(formData).length, 2);

    await submit();
    assert(query("[data-reopened]"), "Карточка с новыми рисунками не открылась");
    const saved = blocks("statement");
    equal(saved.map((block) => block.type), ["image", "image", "text"]);
    equal(saved.slice(0, 2).map((block) => block.alt), ["Первый", "Второй"]);
    assert(saved[0].slot && saved[1].slot && saved[0].slot !== saved[1].slot,
      "Сервер не назначил разные метки рисункам");
    assert(query('[data-field="statement"] .te-image-placeholder[data-image-state="saved"]'),
      "Сохранённые рисунки не восстановлены");
    await submit();
    assert(query("[data-reopened]"), "Сохранённые рисунки не прошли повторную проверку");
  },

  "P3-03: рисунки в вариантах ответа следуют за строкой при перестановке и удалении": async () => {
    await open();
    editText(editorRoot("statement"), "Выберите рисунок.");
    set(field("task_type"), "choice");
    query("[data-add-option]").click();
    query("[data-add-option]").click();
    let options = rows("options");
    set(query(".te-textarea", options[0]), "Первый вариант", "input");
    set(query(".te-textarea", options[1]), "Второй вариант", "input");
    query('[data-action="add-image"]', options[0]).click();
    query('[data-action="add-image"]', options[1]).click();
    options = rows("options");
    const firstImage = query(".te-block--image", options[0]);
    const secondImage = query(".te-block--image", options[1]);
    setImageAlt(firstImage, "Рисунок 1");
    setImageAlt(secondImage, "Рисунок 2");
    selectImage(firstImage, imageFile("figure.png", "red"));
    selectImage(secondImage, imageFile("figure.png", "blue"));
    query("[data-correct-choice] input", options[0]).click();
    const selected = answers().options[0];

    let formData = post();
    equal(answers().options[0].blocks.map((block) => block.type), ["text", "image"]);
    equal(await readBytes(formData.get("content.options[0].blocks[1]")), decodedBytes("red"));
    equal(await readBytes(formData.get("content.options[1].blocks[1]")), decodedBytes("blue"));

    query("[data-down]", rows("options")[0]).click();
    equal(answers().options.map((row) => row.blocks[0].value), ["Второй вариант", "Первый вариант"]);
    equal(answers().answer, selected.ref);
    formData = post();
    equal(await readBytes(formData.get("content.options[0].blocks[1]")), decodedBytes("blue"));
    equal(await readBytes(formData.get("content.options[1].blocks[1]")), decodedBytes("red"));

    query("[data-add-option]").click();
    options = rows("options");
    const third = options.at(-1);
    query('[data-action="add-image"]', third).click();
    const thirdImage = query(".te-block--image", third);
    setImageAlt(thirdImage, "Третий");
    selectImage(thirdImage, imageFile("figure.png", "green"));
    formData = post();
    equal(await readBytes(formData.get("content.options[2].blocks[0]")), decodedBytes("green"));
    query("[data-remove]", rows("options").at(-1)).click();
    equal(rows("options").length, 2);
    formData = post();
    assert(formData.get("content.options[2].blocks[0]") === null,
      "Файл удалённого варианта остался в отправке");
    equal(uploadedFiles(formData).length, 2);

    query("[data-remove]", rows("options")[0]).click();
    formData = post();
    assert(formData.get("content.options[1].blocks[1]") === null,
      "Файл удалённого варианта остался в отправке");
    equal(await readBytes(formData.get("content.options[0].blocks[1]")), decodedBytes("red"));
    equal(uploadedFiles(formData).length, 1);
    equal(answers().answer, selected.ref);

    query("[data-add-option]").click();
    set(query(".te-textarea", rows("options")[1]), "Второй вариант", "input");
    await submit();
    assert(query("[data-reopened]"), "Карточка с рисунком в варианте ответа не открылась");
    const reopened = answers().options[0];
    equal(reopened.blocks[0].value, "Первый вариант");
    equal(reopened.blocks[1].alt, "Рисунок 1");
    assert(reopened.blocks[1].slot, "Сервер не сохранил метку рисунка варианта");
  },

  "P3-03: рисунки в элементах и вариантах соответствия следуют за строками": async () => {
    await open("matching");
    let elementRows = rows("elements");
    let optionRows = rows("options");
    query('[data-action="add-image"]', elementRows[0]).click();
    query('[data-action="add-image"]', elementRows[1]).click();
    query('[data-action="add-image"]', optionRows[0]).click();
    elementRows = rows("elements");
    optionRows = rows("options");
    const firstElement = query(".te-block--image", elementRows[0]);
    const secondElement = query(".te-block--image", elementRows[1]);
    const firstOption = query(".te-block--image", optionRows[0]);
    setImageAlt(firstElement, "Элемент A");
    setImageAlt(secondElement, "Элемент B");
    setImageAlt(firstOption, "Вариант 1");
    selectImage(firstElement, imageFile("same.png", "red"));
    selectImage(secondElement, imageFile("same.png", "blue"));
    selectImage(firstOption, imageFile("same.png", "green"));

    let formData = post();
    equal(await readBytes(formData.get("content.elements[0].blocks[1]")), decodedBytes("red"));
    equal(await readBytes(formData.get("content.elements[1].blocks[1]")), decodedBytes("blue"));
    equal(await readBytes(formData.get("content.options[0].blocks[1]")), decodedBytes("green"));

    query('[data-up]', rows("elements")[1]).click();
    query('[data-down]', rows("options")[0]).click();
    formData = post();
    equal(await readBytes(formData.get("content.elements[0].blocks[1]")), decodedBytes("blue"));
    equal(await readBytes(formData.get("content.elements[1].blocks[1]")), decodedBytes("red"));
    equal(await readBytes(formData.get("content.options[1].blocks[1]")), decodedBytes("green"));

    set(field("grade"), "10");
    equal(await submit(), 422);
    set(field("grade"), "9");
    await submit();
    assert(query("[data-reopened]"), "Соответствие с рисунками не открылось");
    equal(await readAssetBytes(rows("elements")[0]), decodedBytes("blue"));
    equal(await readAssetBytes(rows("elements")[1]), decodedBytes("red"));
    equal(await readAssetBytes(rows("options")[1]), decodedBytes("green"));
  },

  "P3-03: замена и удаление локальных рисунков после HTTP 422": async () => {
    await open();
    editText(editorRoot("statement"), "Исходный текст.");
    const statement = editorRoot("statement");
    query('[data-action="add-image"]', statement).click();
    query('[data-action="add-image"]', statement).click();
    let images = imageBlocks(statement);
    setImageAlt(images[0], "Заменить");
    setImageAlt(images[1], "Удалить");
    selectImage(images[0], imageFile("old.png", "red"));
    selectImage(images[1], imageFile("delete.png", "blue"));
    let formData = post();
    equal(await readBytes(formData.get("content.statement[1]")), decodedBytes("red"));
    equal(await readBytes(formData.get("content.statement[2]")), decodedBytes("blue"));

    set(field("numeric_answer"), "0,5");
    set(field("grade"), "10");
    equal(await submit(), 422);
    const firstPreview = query("img[data-image-preview]", images[0]).src;
    selectImage(images[0], imageFile("new.png", "green"));
    images = imageBlocks(statement);
    setImageAlt(images[0], "Заменённое описание");
    const replacedPreview = query("img[data-image-preview]", images[0]).src;
    assert(replacedPreview && replacedPreview !== firstPreview,
      "Предпросмотр замены не обновился");
    formData = post();
    equal(await readBytes(formData.get("content.statement[1]")), decodedBytes("green"));
    equal(formData.get("content.statement[1]").name, "new.png");
    equal(uploadedFiles(formData).map(([, file]) => file.name), ["new.png", "delete.png"]);

    query('[data-op="del"]', imageBlocks(statement)[1]).click();
    formData = post();
    equal(uploadedFiles(formData).length, 1);
    assert(formData.get("content.statement[2]") === null, "Удалённый файл остался в отправке");
    equal(await readBytes(formData.get("content.statement[1]")), decodedBytes("green"));
    equal(formData.get("content.statement[1]").name, "new.png");
    equal(uploadedFiles(formData).map(([, file]) => file.name), ["new.png"]);

    set(field("grade"), "9");
    await submit();
    assert(query("[data-reopened]"), "Замена рисунка не прошла проверку");
    const saved = blocks("statement");
    equal(saved.map((block) => block.type), ["text", "image"]);
    equal(saved[1].alt, "Заменённое описание");
    equal(await readAssetBytes(statementImages()[0]), decodedBytes("green"));
  },

  "Сохранённые рисунки: ошибка в другом поле, исправление и повторная отправка": async () => {
    await open("proof");
    assert(query('[data-field="statement"] .te-image-placeholder[data-image-slot="triangle_abc"]'),
      "Сохранённый рисунок условия не восстановлен");
    assert(query('[data-field="hint"] .te-image-placeholder[data-image-slot="hint_triangles"]'),
      "Сохранённый рисунок подсказки не восстановлен");
    assert(!query('[data-field="statement"] img[data-image-preview]'),
      "Сохранённый рисунок показан как локальный файл");
    const savedPreview = query('[data-field="statement"] img[data-image-source]');
    assert(savedPreview, "Сохранённый рисунок не показан из разрешённого источника");
    await waitForImage(savedPreview);
    equal(savedPreview.naturalWidth, 96);

    query('[data-field="statement"] [data-action="toggle-blocks"]').click();
    let statementImage = query(".te-block--image", editorRoot("statement"));
    equal(query("[data-image-input]", statementImage).files.length, 0);
    assert(query('.te-image-placeholder[data-image-state="saved"]', statementImage),
      "Нет состояния сохранённого рисунка");
    setImageAlt(statementImage, "Обновлённое описание треугольника");

    query('[data-field="hint"] [data-action="toggle-blocks"]').click();
    const hintImages = imageBlocks(editorRoot("hint"));
    equal(hintImages.length, 1);
    query('[data-op="del"]', hintImages[0]).click();
    equal(imageBlocks(editorRoot("hint")).length, 0);

    set(field("grade"), "10");
    await submit();
    assert(query(".ta-errors"), "Ошибка другого поля не показана");
    equal(field("grade").value, "10");
    let afterError = blocks("statement").find((block) => block.type === "image");
    equal(afterError.slot, "triangle_abc");
    equal(afterError.alt, "Обновлённое описание треугольника");
    assert(!blocks("hint").some((block) => block.type === "image"),
      "Удалённый рисунок вернулся после ошибки");
    equal(uploadedFiles(post()).length, 0,
      "Сохранённые рисунки переданы как новые файлы");

    set(field("grade"), "9");
    await submit();
    assert(query("[data-reopened]"), "Сохранённая карточка с рисунком не открылась после исправления");
    const reopenedImage = blocks("statement").find((block) => block.type === "image");
    equal(reopenedImage.slot, "triangle_abc");
    equal(reopenedImage.alt, "Обновлённое описание треугольника");
    assert(!blocks("hint").some((block) => block.type === "image"),
      "Удалённый рисунок сохранился");

    query('[data-field="statement"] [data-action="toggle-blocks"]').click();
    statementImage = query(".te-block--image", editorRoot("statement"));
    setImageAlt(statementImage, "Заменённый треугольник");
    selectImage(statementImage, imageFile("replacement.png", "green"));
    const formData = post();
    const statementBlocks = blocks("statement");
    const imageIndex = statementBlocks.findIndex((block) => block.type === "image");
    equal(await readBytes(formData.get(`content.statement[${imageIndex}]`)), decodedBytes("green"));
    equal(formData.get(`content.statement[${imageIndex}]`).name, "replacement.png");
    equal(uploadedFiles(formData).length, 1);
    await submit();
    assert(query("[data-reopened]"), "Замена сохранённого рисунка не прошла проверку");
    const finalImage = blocks("statement").find((block) => block.type === "image");
    equal(finalImage.slot, "triangle_abc");
    equal(finalImage.alt, "Заменённый треугольник");
    await submit();
    assert(query("[data-reopened]"), "Новая привязка сохранённого рисунка потерялась");
  },

  "Сервер стенда отклоняет чужую метку сохранённого рисунка": async () => {
    await open("proof");
    const payload = query('[data-field="statement"] [data-payload]');
    const data = JSON.parse(payload.value);
    data.find((block) => block.type === "image").slot = "graph_a";
    payload.value = JSON.stringify(data);
    await submit();
    assert(query(".ta-errors")?.textContent.includes("не относится к редактируемой карточке"),
      "Чужая метка рисунка не отклонена");
    const source = await fetch("/task-editor/asset/number/triangle_abc");
    equal(source.status, 404);
    equal(blocks("statement").find((block) => block.type === "image").slot, "graph_a");
    await open("proof");
    equal(blocks("statement").find((block) => block.type === "image").slot, "triangle_abc");
  },

  "Недоступный источник показывает ошибку, сохраняя метку рисунка": async () => {
    await open("proof");
    const figure = statementImages()[0];
    const image = query("img[data-image-source]", figure);
    await waitForImage(image);
    image.src = "/task-editor/asset/number/triangle_abc";
    await waitForImage(image);
    equal(figure.textContent, "Рисунок недоступен.");
    equal(blocks("statement").find((block) => block.type === "image").slot, "triangle_abc");
  },

  "F-01: одинаковые имена разных PNG, перестановка и 10 → HTTP 422 → 9 без повторного выбора": async () => {
    await open();
    const statement = editorRoot("statement");
    query('[data-action="add-image"]', statement).click();
    query('[data-action="add-image"]', statement).click();
    let images = imageBlocks(statement);
    equal(images.length, 2);
    setImageAlt(images[0], "Красный");
    setImageAlt(images[1], "Синий");
    selectImage(images[0], imageFile("same.png", "red"));
    selectImage(images[1], imageFile("same.png", "blue"));
    query('[data-op="up"]', imageBlocks(statement)[1]).click();
    images = imageBlocks(statement);
    equal(images.map((block) => query(".te-alt-input", block).value), ["Синий", "Красный"]);
    assert(images.every((block) => query("img[data-image-preview]", block)),
      "Предпросмотр потерян после перестановки");
    set(field("numeric_answer"), "0,5");
    set(field("grade"), "10");
    const documentBeforeError = frame.contentDocument;
    const tokenBeforeError = query('[name="csrfmiddlewaretoken"]').value;
    equal(warnsBeforeUnload(), true);
    equal(await submit(), 422);
    assert(frame.contentDocument === documentBeforeError, "Страница перезагрузилась при HTTP 422");
    equal(warnsBeforeUnload(), true);
    assert(query(".ta-errors"), "Ошибка формы не показана");
    equal(field("grade").value, "10");
    equal(field("numeric_answer").value, "0,5");
    equal(query('[name="csrfmiddlewaretoken"]').value, tokenBeforeError, "CSRF-токен потерян");
    equal(blocks("statement"), [
      { type: "image", slot: "", alt: "Синий" },
      { type: "image", slot: "", alt: "Красный" },
    ]);
    images = imageBlocks(statement);
    equal(images.map((block) => query("[data-image-input]", block).files[0].name),
      ["same.png", "same.png"]);
    assert(images.every((block) => query("img[data-image-preview]", block)),
      "Выбранные файлы потеряны после HTTP 422");
    assert(!query(".te-image-placeholder figcaption"), "Появилась подпись под рисунком");
    assert(!statement.textContent.includes("Добавить текст…"), "Показан пустой заполнитель текста");
    const formData = post();
    equal(await readBytes(formData.get("content.statement[0]")), decodedBytes("blue"));
    equal(await readBytes(formData.get("content.statement[1]")), decodedBytes("red"));
    equal(formData.get("replacement_slots"), "[]");

    set(field("grade"), "9");
    const win = frame.contentWindow;
    let warnedOnSave;
    win.addEventListener("pagehide", () => { warnedOnSave = warnsBeforeUnload(win); }, { once: true });
    await submit();
    equal(warnedOnSave, false);
    equal(warnsBeforeUnload(), false);
    assert(query("[data-reopened]"), "Повторная отправка без выбора файла не прошла");
    const saved = blocks("statement");
    equal(saved.map((block) => block.alt), ["Синий", "Красный"]);
    assert(saved[0].slot && saved[1].slot && saved[0].slot !== saved[1].slot,
      "Сервер не назначил разные метки");
    const figures = statementImages();
    equal(figures.length, 2);
    equal(await readAssetBytes(figures[0]), decodedBytes("blue"));
    equal(await readAssetBytes(figures[1]), decodedBytes("red"));
    equal(all("img[data-image-source]", editorRoot("statement")).map((img) => img.alt),
      ["Синий", "Красный"]);
    assert(!query("figcaption, .te-image-alt, .te-image-label"), "Видны подписи под рисунком");
  },

  "F-01/F-03: замена triangle_abc и видимая ошибка при 10 → HTTP 422 → 9": async () => {
    await open("proof");
    await submit();
    assert(query("[data-reopened]"), "Нет исходного сообщения об успехе");
    const statement = editorRoot("statement");
    const formerAlt = blocks("statement").find((block) => block.type === "image").alt;
    const formerBytes = await readAssetBytes(statementImages()[0]);
    assert(formerAlt !== "", "В образце нет прежнего описания");
    query('[data-field="statement"] [data-action="toggle-blocks"]').click();
    let image = query(".te-block--image", statement);
    const savedImage = query("img[data-image-source]", image);
    await waitForImage(savedImage);
    equal(savedImage.alt, formerAlt, "Прежнее описание не использовано как HTML alt");
    selectImage(image, imageFile("new_triangle.png", "green"));
    const alt = query(".te-alt-input", image);
    alt.focus();
    setImageAlt(image, "Новая замена");
    const dialog = showPreview();
    const replacement = query('.task-image img[alt="Новая замена"]', dialog);
    await waitForImage(replacement);
    assert(replacement.src.startsWith("blob:") && replacement.naturalHeight === 2,
      "Предпросмотр показал старый рисунок вместо замены");
    closePreview();
    set(field("grade"), "10");
    const documentBeforeError = frame.contentDocument;
    const submitButton = query('button[type="submit"]');
    submitButton.scrollIntoView({ block: "end", behavior: "instant" });
    const viewportHeight = frame.contentWindow.innerHeight;
    assert(field("grade").getBoundingClientRect().bottom < 0 &&
      submitButton.getBoundingClientRect().bottom <= viewportHeight,
      "Проверка должна отправлять длинную форму снизу");
    const latestText = query(".te-textarea", statement);
    latestText.focus({ preventScroll: true });
    const changed = "  Последний ввод перед отправкой\n\nАбзац  ";
    set(latestText, changed, "input");
    equal(await submit(), 422);
    assert(frame.contentDocument === documentBeforeError, "Страница перезагрузилась при HTTP 422");
    assert(!form().inert && !query(".ta-send-status").textContent, "Блокировка осталась после HTTP 422");
    const error = query(".ta-errors");
    assert(error?.textContent.includes("Класс"), "Ошибка класса не показана");
    assert(!query("[data-reopened]"), "Старое сообщение об успехе осталось");
    equal(frame.contentDocument.activeElement === error, true);
    const rect = error.getBoundingClientRect();
    assert(rect.top >= 0 && rect.bottom <= viewportHeight, "Ошибку не прокрутили в видимую область");
    equal(latestText.value, changed);
    image = query(".te-block--image", statement);
    assert(query("img[data-image-preview]", image), "Выбранная замена потеряна после HTTP 422");
    equal(query("[data-image-input]", image).files[0].name, "new_triangle.png");
    equal(query(".te-alt-input", image).value, "Новая замена");
    const formData = post();
    equal(JSON.parse(formData.get("replacement_slots")), ["triangle_abc"]);
    const index = blocks("statement").findIndex((block) => block.type === "image");
    equal(await readBytes(formData.get(`content.statement[${index}]`)), decodedBytes("green"));

    equal(await submit(), 422);
    equal(all(".ta-errors").length, 1);
    equal(all(".ta-errors li").length, 1);
    set(field("grade"), "9");
    await submit();
    assert(query("[data-reopened]"), "Замена сохранённого рисунка не прошла проверку");
    await navigate(() => frame.contentWindow.location.reload());
    const reopened = blocks("statement").find((block) => block.type === "image");
    equal(blocks("statement")[0].value, changed);
    equal(reopened.slot, "triangle_abc");
    equal(reopened.alt, "Новая замена");
    const figure = statementImages()[0];
    equal(await readAssetBytes(figure), decodedBytes("green"), "Сохранился старый рисунок");
    assert(JSON.stringify(formerBytes) !== JSON.stringify(decodedBytes("green")),
      "Тестовый файл замены совпадает с исходным");
    equal(query("img[data-image-source]", figure).alt, "Новая замена");
  },

  "Условие только из рисунков: один, два, пустое описание и прежний alt": async () => {
    await open();
    const statement = editorRoot("statement");
    query('[data-action="add-image"]', statement).click();
    assert(!statement.textContent.includes("Добавить текст…"), "Показан пустой заполнитель");
    equal(blocks("statement"), [{ type: "image", slot: "", alt: "" }]);
    selectImage(query(".te-block--image", statement), imageFile("only.png", "red"));
    set(field("numeric_answer"), "0,5");
    await submit();
    assert(query("[data-reopened]"), "Условие из одного рисунка без описания не принято");
    equal(blocks("statement").map((block) => block.type), ["image"]);
    equal(blocks("statement")[0].alt, "");
    equal(await readAssetBytes(statementImages()[0]), decodedBytes("red"));
    equal(query("img[data-image-source]", statementImages()[0]).alt, "");

    await open();
    query('[data-action="add-image"]', editorRoot("statement")).click();
    query('[data-action="add-image"]', editorRoot("statement")).click();
    let images = imageBlocks(editorRoot("statement"));
    setImageAlt(images[0], "   ");
    selectImage(images[0], imageFile("a.png", "blue"));
    selectImage(images[1], imageFile("b.png", "green"));
    set(field("numeric_answer"), "0,5");
    const dialog = showPreview();
    const photoOnly = query(".task-blocks", dialog);
    equal([...photoOnly.children].map((item) => item.tagName), ["FIGURE", "FIGURE"]);
    equal(photoOnly.textContent, "");
    for (const image of all("img", photoOnly)) {
      await waitForImage(image);
      assert(image.naturalWidth > 0 && image.alt === "", "Нет фотографии без подписи");
    }
    closePreview();
    await submit();
    assert(query("[data-reopened]"), "Условие из двух рисунков не принято");
    equal(blocks("statement").map((block) => block.alt), ["", ""]);
    const savedImages = all("img[data-image-source]", editorRoot("statement"));
    equal(savedImages.length, 2);
    for (const image of savedImages) {
      await waitForImage(image);
      assert(image.naturalWidth > 0, "Рисунок не отобразился");
      equal(image.alt, "");
    }
    equal(await readAssetBytes(statementImages()[0]), decodedBytes("blue"));
    equal(await readAssetBytes(statementImages()[1]), decodedBytes("green"));

    await open("proof");
    const former = blocks("statement").find((block) => block.type === "image");
    equal(former.alt, "Равнобедренный треугольник ABC с медианой AM");
    const saved = query("img[data-image-source]", statementImages()[0]);
    await waitForImage(saved);
    equal(saved.alt, former.alt);
    assert(!query("figcaption, .te-image-alt, .te-image-label"), "Видны подписи под рисунком");
  },

  "Замена одного и удаление другого сохранённого рисунка после ошибки": async () => {
    await open("proof");
    query('[data-field="statement"] [data-action="toggle-blocks"]').click();
    query('[data-field="hint"] [data-action="toggle-blocks"]').click();
    const statementImage = query(".te-block--image", editorRoot("statement"));
    setImageAlt(statementImage, "Заменённый треугольник");
    selectImage(statementImage, imageFile("replace.png", "green"));
    query('[data-op="del"]', query(".te-block--image", editorRoot("hint"))).click();
    set(field("grade"), "10");
    const documentBeforeError = frame.contentDocument;
    await submit();
    assert(frame.contentDocument === documentBeforeError, "Страница перезагрузилась при HTTP 422");
    assert(query(".ta-errors"), "Ошибка формы не показана");
    assert(query("img[data-image-preview]", query(".te-block--image", editorRoot("statement"))),
      "Замена потеряна после HTTP 422");
    equal(imageBlocks(editorRoot("hint")).length, 0, "Удалённый рисунок вернулся");
    const formData = post();
    equal(JSON.parse(formData.get("replacement_slots")), ["triangle_abc"]);
    equal(uploadedFiles(formData).length, 1);
    const index = blocks("statement").findIndex((block) => block.type === "image");
    equal(await readBytes(formData.get(`content.statement[${index}]`)), decodedBytes("green"));

    set(field("grade"), "9");
    await submit();
    assert(query("[data-reopened]"), "Исправленная карточка не открылась");
    equal(blocks("statement").find((block) => block.type === "image").alt,
      "Заменённый треугольник");
    equal(await readAssetBytes(statementImages()[0]), decodedBytes("green"));
    assert(!blocks("hint").some((block) => block.type === "image"), "Удалённый рисунок сохранился");
  },

  "Невалидный файл отклоняется сервером, выбор сохраняется до исправления": async () => {
    await open();
    editText(editorRoot("statement"), "Условие с рисунком.");
    query('[data-action="add-image"]', editorRoot("statement")).click();
    const block = query(".te-block--image", editorRoot("statement"));
    setImageAlt(block, "Проверка формата");
    selectImage(block, new frame.contentWindow.File(["not a png"], "bad.png", { type: "image/png" }));
    set(field("numeric_answer"), "0,5");
    await submit();
    assert(query(".ta-errors"), "Невалидный файл не отклонён сервером");
    equal(query("[data-image-input]", block).files[0].name, "bad.png");
    selectImage(query(".te-block--image", editorRoot("statement")),
      imageFile("fixed.png", "red"));
    await submit();
    assert(query("[data-reopened]"), "Исправленный файл не принят");
    equal(await readAssetBytes(statementImages()[0]), decodedBytes("red"));
  },

  "Регрессия: потеря ожидаемой замены не сохраняет старый рисунок как новый": async () => {
    await open("proof");
    const before = blocks("statement").find((block) => block.type === "image").alt;
    const originalBytes = await readAssetBytes(statementImages()[0]);
    const body = post();
    body.set("grade", "9");
    body.set("replacement_slots", JSON.stringify(["triangle_abc"]));
    const response = await fetch("/task-editor?card=proof", {
      method: "POST",
      body,
      credentials: "same-origin",
      headers: { "X-Requested-With": "fetch" },
    });
    assert(response.status === 422, `Ожидался HTTP 422, получен ${response.status}`);
    const html = await response.text();
    assert(html.includes("Файл замены рисунка не передан"),
      "Сервер не сообщил о потере файла замены");
    await open("proof");
    equal(await readAssetBytes(statementImages()[0]), originalBytes);
    equal(blocks("statement").find((block) => block.type === "image").alt, before);
  },

  "Заголовок «Условие» внутри рамки fieldset с верхним отступом": async () => {
    await open("proof");
    const legends = all(".task-author fieldset.ta-section > legend");
    const condition = legends.find((item) => item.textContent === "Условие");
    const card = legends.find((item) => item.textContent === "Карточка задания");
    const criteria = legends.find((item) => item.textContent.includes("Критерии оценивания"));
    assert(condition && card && criteria, "Заголовки секций не найдены");
    equal(all("h1, h2, h3").filter((item) => item.textContent.trim() === "Условие").length, 0,
      "Заголовок «Условие» продублирован");
    const rect = condition.getBoundingClientRect();
    const box = condition.parentElement.getBoundingClientRect();
    const cardRect = card.getBoundingClientRect();
    const cardBox = card.parentElement.getBoundingClientRect();
    assert(rect.top > box.top + 4, "Заголовок «Условие» не внутри рамки fieldset");
    assert(parseFloat(getComputedStyle(condition.parentElement).paddingTop) >= 8,
      "Нет нормального верхнего отступа");
    assert(Math.abs((rect.top - box.top) - (cardRect.top - cardBox.top)) < 1,
      "Отступ «Условия» не согласован с «Карточкой задания»");
    const criteriaOffset = criteria.getBoundingClientRect().top -
      criteria.parentElement.getBoundingClientRect().top;
    assert(Math.abs((rect.top - box.top) - criteriaOffset) < 1,
      "Отступ «Условия» не согласован с «Критериями оценивания»");
    for (const legend of [card, condition, criteria]) {
      const content = legend.nextElementSibling.getBoundingClientRect();
      const heading = legend.getBoundingClientRect();
      assert(content.top > heading.bottom && Math.abs(content.left - heading.left) < 1,
        `Содержимое секции «${legend.textContent}» не под заголовком`);
    }
  }
};

(async () => {
  let passed = 0;
  for (const [name, run] of Object.entries(cases)) {
    try {
      await run();
      results.textContent += `✓ ${name}\n`;
      passed += 1;
    } catch (error) {
      results.textContent += `✗ ${name}\n  ${error.message}\n`;
    }
  }
  results.textContent += `Итого: ${passed}/${Object.keys(cases).length}\n`;
})();
