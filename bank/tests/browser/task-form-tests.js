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

function assert(ok, message) {
  if (!ok) throw new Error(message);
}

function equal(actual, expected) {
  assert(JSON.stringify(actual) === JSON.stringify(expected),
    `${JSON.stringify(actual)} ≠ ${JSON.stringify(expected)}`);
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

function submit() {
  return navigate(() => query('button[type="submit"]').click());
}

function set(element, value, event = "change") {
  element.value = value;
  element.dispatchEvent(new frame.contentWindow.Event(event, { bubbles: true }));
}

function editText(node, value) {
  query("[data-edit-text]", node).click();
  set(query(".te-textarea", node), value, "input");
}

const cases = {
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
    checkbox.click();
    equal(query("select", rule).value, "");
    set(field("grade"), "10");
    await submit();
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
