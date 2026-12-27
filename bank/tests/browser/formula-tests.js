"use strict";

// Run in a real browser: see bank/tests/browser_stand.py. Only the fixture
// creates instances. These checks drive controls and read the serialized v1.
const frame = document.querySelector("iframe");
const win = frame.contentWindow;
const doc = () => win.document;
const first = () => doc().querySelector('[data-field="first"]');
const other = () => doc().querySelector('[data-field="other"]');
const get = (selector, root = first()) => root.querySelector(selector);
const click = (selector, root) => get(selector, root).click();
const tool = '[data-action="add-formula"]';
const edit = "[data-edit-formula]";
const confirm = "[data-formula-confirm]";
const source = "[data-formula-source]";
const result = "[data-formula-preview] .task-math";
const text = value => ({ type: "text", value });
const latex = (value, display = false) => ({ type: "latex", value, display });
const raw = root => get("[data-payload]", root).value;
const blocks = root => JSON.parse(raw(root));
const field = name => get(`.te-builder input[aria-label="${name}"]:not(.te-gap)`);
const key = name => click(`[data-key="${name}"]`);
const active = () => doc().activeElement;
const cases = new Map();

function assert(ok, message) {
  if (!ok) throw new Error(message);
}
function equal(actual, expected) {
  assert(JSON.stringify(actual) === JSON.stringify(expected),
    `${JSON.stringify(actual)} ≠ ${JSON.stringify(expected)}`);
}
function input(element, value) {
  element.focus();
  element.value = value;
  element.dispatchEvent(new win.Event("input", { bubbles: true }));
}
function shortcut(element, start, end = start) {
  element.focus();
  element.setSelectionRange(start, end, "backward");
  element.dispatchEvent(new win.KeyboardEvent("keydown", {
    bubbles: true, cancelable: true, code: "Equal", key: "=", altKey: true
  }));
}
function checkResult(expected) {
  assert(!get(confirm).disabled && get(`${result} .katex`), "Нет результата KaTeX");
  equal(get(result).dataset.latex, expected);
}
function invalid() {
  assert(get(confirm).disabled && !get(result) && !get("[data-formula-error]").hidden,
    "Нужны блокировка, очистка и сообщение об ошибке");
}

cases.set("Вложенная дробь в середине предложения → новый экземпляр из v1 → показатель 3", () => {
  const before = "Вычислите ", after = " при y > 0.";
  win.reopen(JSON.stringify([text(before + after)]));
  click("[data-edit-text]");
  shortcut(get(".te-textarea"), before.length);
  assert(active() === field("Выражение"), "Начальный фокус");
  key("frac");
  assert(active() === field("Числитель"), "Фокус в числителе");
  key("sqrt");
  input(active(), "x+1");
  invalid();
  field("Знаменатель").focus();
  key("pow");
  input(active(), "y");
  input(field("Показатель"), "2");
  const value = "\\frac{\\sqrt{x+1}}{{y}^{2}}";
  checkResult(value);
  equal(blocks(), [text(before + after)]);
  click(confirm);
  equal(blocks(), [text(before), latex(value), text(after)]);
  equal([active().value, active().selectionStart], [after, 0]);
  win.reopen();
  click(edit);
  equal(field("Под корнем").value, "x+1");
  input(field("Показатель"), "3");
  click(confirm);
  equal(blocks(), [text(before), latex(value.replace("{2}", "{3}")), text(after)]);
});

cases.set("Пример, очистка, отмена, положение курсора и выделенная сумма", () => {
  const original = raw();
  click(tool);
  click("[data-example]");
  const example = "\\frac{\\sqrt{{x}^{2}+5}}{2x-3}";
  checkResult(example);
  click("[data-clear]");
  assert(!get(result) && get(confirm).disabled, "Очистка результата");
  click("[data-undo]");
  checkResult(example);
  click("[data-clear]");
  input(active(), "a+x+1=b");
  active().setSelectionRange(2, 5);
  key("pow");
  input(active(), "2");
  checkResult("a+{\\left(x+1\\right)}^{2}=b");
  click("[data-source-mode]");
  click("[data-visual-mode]");
  equal(field("Показатель").value, "2");
  click("[data-formula-cancel]");
  equal(raw(), original);
});

cases.set("Три строки системы, вложенный корень и повторное открытие", () => {
  win.reopen("[]");
  click(tool);
  key("system");
  input(active(), "x=1");
  input(field("Уравнение 2"), "y=2");
  click(".te-equations button");
  invalid();
  input(active(), "z=");
  key("sqrt");
  input(active(), "9");
  const expected = "\\begin{cases}{x=1}\\\\{y=2}\\\\{z=\\sqrt{9}}\\end{cases}";
  checkResult(expected);
  click(confirm);
  equal(blocks(), [latex(expected, true)]);
  win.reopen();
  click(edit);
  equal(field("Уравнение 3").value, "z=");
  equal(field("Под корнем").value, "9");
});

cases.set("Простые записи, исходные пробелы, CRLF и смена расположения", () => {
  for (const [value, label, expected] of [
    [" x^2\r\n", "Показатель", "2"], ["x_1", "Индекс", "1"],
    ["\\frac{3}{4}", "Знаменатель", "4"], ["\\sqrt[3]{8}", "Степень корня", "3"],
    ["(x+1)^2", "Выражение", "x+1"], ["[1;2)", "Правая граница", "2"],
    ["\\begin{cases}x=1\\\\y=2\\end{cases}", "Уравнение 2", "y=2"],
    ["\\log_2(x)", "Основание логарифма", "2"], ["\\tg(x)", "Аргумент", "x"]
  ]) {
    win.reopen(JSON.stringify([latex(value)]));
    click(edit);
    equal(field(label).value, expected);
    click("[data-source-mode]");
    click("[data-visual-mode]");
    click("[data-placement-display]");
    click(confirm);
    equal(blocks(), [latex(value, true)]);
  }
});

cases.set("Сложный LaTeX: только явное создание заново, восстановление исходника", () => {
  const value = "  \\sum_{i=1}^{n} i + \\begin{pmatrix}1&2\\\\3&4\\end{pmatrix}\r\n";
  win.reopen(JSON.stringify([latex(value)]));
  click(edit);
  click("[data-visual-mode]");
  assert(!get("[data-manual-note]").hidden && !get("[data-manual]").hidden, "Нет пояснения");
  checkResult(value);
  click("[data-restart]");
  assert(get(confirm).disabled, "Новая формула пуста");
  click("[data-undo]");
  equal(get(source).value, value.replace("\r\n", "\n"));
  click(confirm);
  equal(blocks(), [latex(value)]);
});

cases.set("Каждая кнопка, пары вложенных шаблонов и локальный KaTeX", () => {
  const { templates, node, encode, decode } = win.ZadachnikFormula;
  const expectedTemplates = {
    frac: "\\frac{x}{x}", pow: "{x}^{x}", sub: "{x}_{x}", sqrt: "\\sqrt{x}",
    root: "\\sqrt[{x}]{x}", log: "\\log_{x}\\left(x\\right)", round: "\\left(x\\right)",
    square: "\\left[x\\right]", abs: "\\left|x\\right|", system: "\\begin{cases}{x}\\\\{x}\\end{cases}",
    "()": "\\left(x;\\,x\\right)", "[]": "\\left[x;\\,x\\right]",
    "(]": "\\left(x;\\,x\\right]", "[)": "\\left[x;\\,x\\right)",
    sin: "\\sin\\left(x\\right)", cos: "\\cos\\left(x\\right)", ln: "\\ln\\left(x\\right)",
    tg: "\\operatorname{tg}\\left(x\\right)", ctg: "\\operatorname{ctg}\\left(x\\right)"
  };
  equal(Object.keys(templates).sort(), Object.keys(expectedTemplates).sort());
  click(tool);
  for (const tab of first().querySelectorAll(".te-tabs button")) {
    tab.click();
    for (const item of first().querySelectorAll("[data-key]")) {
      click("[data-clear]");
      item.click();
      for (const slot of first().querySelectorAll(".te-builder input:not(.te-gap)")) {
        if (!slot.value) input(slot, "x");
      }
      assert(!get(confirm).disabled && get(`${result} .katex`), item.title);
      const expected = expectedTemplates[item.dataset.key] || get(result).dataset.latex;
      checkResult(expected);
      click("[data-source-mode]");
      click("[data-visual-mode]");
      assert(!get("[data-visual]").hidden, expected);
      checkResult(expected);
      if (["tg", "ctg"].includes(item.title)) {
        assert(get(`${result} .katex-html`).textContent.includes(item.title), item.title);
      }
    }
  }
  const filled = (kind, content) => node(kind, ...templates[kind].slice(2).map(() => content));
  for (const a of Object.keys(templates)) {
    for (const b of Object.keys(templates)) {
      const tree = ["", filled(a, ["", filled(b, ["x"]), ""]), ""];
      const code = encode(tree);
      equal(encode(decode(code)), code);
      win.ZadachnikDisplay.renderFormula(code, doc().createElement("span"), true);
    }
  }
});

cases.set("FIX-01: старое выделение после изменения формулы", () => {
  win.reopen(JSON.stringify([text("Найдите значение"), latex("x=2")]));
  click("[data-edit-text]");
  get(".te-textarea").setSelectionRange(0, 7);
  click(edit);
  input(active(), "x=25");
  click(confirm);
  click(tool);
  input(active(), "y");
  click(confirm);
  equal(blocks(), [text("Найдите значение"), latex("x=25"), latex("y", true)]);
});

cases.set("FIX-02: изоляция фокуса и истории, Отмена, Esc, close()", async () => {
  click("[data-edit-text]", other());
  const foreign = get(".te-textarea", other());
  const value = raw(other());
  const dialog = get("dialog");
  for (const dismiss of [
    () => click("[data-formula-cancel]"),
    () => dialog.dispatchEvent(new win.Event("cancel", { cancelable: true })),
    () => new Promise(resolve => {
      dialog.addEventListener("close", resolve, { once: true });
      dialog.close();
    })
  ]) {
    foreign.focus();
    foreign.setSelectionRange(0, 7);
    click(tool);
    assert(get("[data-undo]").disabled, "Общая история");
    click("[data-example]");
    await dismiss();
    assert(!dialog.open && active() === get(tool), "Фокус в первом редакторе");
    equal(raw(other()), value);
  }
  shortcut(foreign, 0, 7);
  assert(get("[data-undo]", other()).disabled, "Чужая история");
  click("[data-formula-cancel]", other());
  assert(active() === foreign, "Возврат к собственному тексту");
  equal([foreign.selectionStart, foreign.selectionEnd, foreign.selectionDirection], [0, 7, "backward"]);
});

cases.set("FIX-03: LF, CRLF, CR, замена выделения и продолжение ввода", () => {
  for (const nl of ["\n", "\r\n", "\r"]) {
    const left = nl + nl + "  Альфа", right = "  Бета" + nl + nl + "\tХвост  ";
    win.reopen(JSON.stringify([text(left + nl + "УБРАТЬ" + right)]));
    click("[data-edit-text]");
    const area = get(".te-textarea");
    shortcut(area, area.value.indexOf("\nУБРАТЬ"), area.value.indexOf("  Бета"));
    input(active(), "x");
    click(confirm);
    const rightInput = active();
    rightInput.dispatchEvent(new win.InputEvent("beforeinput", { bubbles: true, data: "z" }));
    rightInput.setRangeText("z", rightInput.selectionStart, rightInput.selectionEnd, "end");
    rightInput.dispatchEvent(new win.InputEvent("input", { bubbles: true, data: "z" }));
    equal(blocks(), [text(left), latex("x"), text("z" + right)]);
  }
});

cases.set("FIX-04: ошибка, исправление, пустой шаблон, безопасный текст", () => {
  win.reopen(JSON.stringify([latex("x")]));
  click(edit);
  const original = raw();
  click("[data-source-mode]");
  for (const value of ["\\frac{1}{", "\\unknown{<img src=x>}", "\\frac{}{2}"]) {
    input(get(source), value);
    invalid();
    equal(get(source).value, value);
    assert(!get("img"), "HTML вместо текста");
    equal(raw(), original);
  }
  input(get(source), "\\frac{1}{2}");
  checkResult("\\frac{1}{2}");
  click("[data-visual-mode]");
  input(field("Знаменатель"), "");
  invalid();
  input(field("Знаменатель"), "3");
  checkResult("\\frac{1}{3}");
});

cases.set("FIX-05: 1366×768 и 360×768, прокрутка, ресурсы", async () => {
  await doc().fonts.ready;
  const sizes = get('[data-field="sizes"]', doc());
  for (const width of [1366, 360]) {
    frame.width = width;
    await new Promise(resolve => win.requestAnimationFrame(resolve));
    win.ZadachnikDisplay.refit();
    equal([win.innerWidth, win.innerHeight], [width, 768]);
    const [short, long] = sizes.querySelectorAll(".task-math");
    assert(!short.classList.contains("task-math--scroll") && short.querySelector(".katex"), "Корень");
    click(edit, sizes);
    for (const mode of ["inline", "display"]) {
      click(`[data-placement-${mode}]`, sizes);
      for (const selector of [".te-builder", ".te-preview", result]) {
        const element = get(selector, sizes);
        assert(element.scrollWidth <= element.clientWidth, `Прокрутка под корнем: ${selector}`);
      }
    }
    click("[data-formula-cancel]", sizes);
    assert(long.scrollWidth > long.clientWidth && win.getComputedStyle(long).overflowX === "auto",
      "Локальная прокрутка");
    click(tool);
    click("[data-example]");
    const dialog = get("dialog");
    const rect = dialog.getBoundingClientRect();
    assert(rect.left >= 0 && rect.right <= width && rect.top >= 0 && rect.bottom <= 768, "Границы");
    click("[data-clear]");
    input(active(), "a+".repeat(450) + "b");
    const canvas = get(".te-builder");
    assert(canvas.scrollWidth > canvas.clientWidth && get(result).scrollWidth > get(result).clientWidth,
      "Локальная прокрутка длинного выражения");
    assert(dialog.scrollWidth <= dialog.clientWidth, "Ширина диалога");
    equal(doc().documentElement.scrollWidth, doc().documentElement.clientWidth);
    click("[data-formula-cancel]");
  }
  assert(win.performance.getEntriesByType("resource").every(r => new URL(r.name).origin === location.origin),
    "Внешний ресурс");
});

cases.set("FIX-06: многострочные описания и перестановка иллюстраций", () => {
  const a = { type: "image", slot: "a", alt: "\r\n  Верх\r\n\r\n\tНиз  " };
  const b = { type: "image", slot: "b", alt: " Второй\n\tрисунок" };
  win.reopen(JSON.stringify([a, b]));
  click('[data-action="toggle-blocks"]');
  input(get(".te-alt-input"), get(".te-alt-input").value + "\nТест");
  click('[data-op="down"]');
  equal(blocks(), [b, { ...a, alt: a.alt + "\nТест" }]);
});

cases.set("FIX-07: пустой список и блокировка повреждённых данных", () => {
  win.reopen("[]");
  equal(blocks(), []);
  assert(!get(tool).disabled, "Пустой редактор заблокирован");
  for (const value of ["[{", '[{"type":"future"}]', '[{"type":"text","value":"\\ud800"}]']) {
    // Each damaged field locks its containing form, so use a fresh form too.
    const form = doc().createElement("form");
    get("#pair", doc()).before(form);
    form.onsubmit = event => event.preventDefault();
    form.append(first());
    win.reopen(value);
    equal(raw(), value);
    assert(!get("[data-initial-error]").hidden && get(tool).disabled, "Нет блокировки");
    assert(!new win.FormData(form).has("first"), "Повреждённое поле в форме");
    form.requestSubmit();
    assert(active() === get("[data-initial-error]"), "Нет фокуса на ошибке");
    form.before(first());
    form.remove();
  }
});

function visible(math) {
  return math.querySelector(".katex-html").textContent.replace(/[\s\u200b]/g, "");
}

cases.set("F-01: границы сложности до KaTeX, восстановление и автономный вывод", async () => {
  const roots = n => "\\sqrt{".repeat(n) + "x" + "}".repeat(n);
  const allowed = roots(16);
  const rejected = [
    roots(17), roots(150),
    "{".repeat(17) + "x" + "}".repeat(17),
    "\\left(".repeat(17) + "x" + "\\right)".repeat(17),
    "\\begin{matrix}".repeat(17) + "x" + "\\end{matrix}".repeat(17),
    "\\not ".repeat(17) + "x", "\\color{red} ".repeat(17) + "x", "x" + "\u0302".repeat(17),
    "% comment\n".repeat(17) + "x", "\\href{https://example.invalid/%20}{" + roots(17) + "}",
    "\\def\\a{\\sqrt}\\a{x}", "x".repeat(16385)
  ];
  win.reopen("[]");
  click(tool);
  click("[data-source-mode]");
  input(get(source), allowed);
  checkResult(allowed);
  click("[data-visual-mode]");
  equal(get("dialog").querySelectorAll(".te-radical").length, 16);
  click("[data-source-mode]");
  const render = win.katex.render;
  let calls = 0;
  win.katex.render = (...args) => { calls++; return render(...args); };
  try {
    for (const value of rejected) {
      input(get(source), value);
      invalid();
      assert(/вложена|макросов|слишком длинная|процента/.test(get("[data-formula-error]").textContent),
        "Нет отдельного сообщения о сложности");
      click("[data-visual-mode]");
      equal(get(source).value, value);
      assert(!get("[data-manual]").hidden, "Опасная формула попала в визуальный режим");
      equal(win.ZadachnikFormula.decode(value), null);
      equal(calls, 0);
    }
    click("[data-formula-cancel]");
    win.reopen(JSON.stringify([latex(roots(150), true), text(" рядом "), latex("x=2")]));
    equal(calls, 1); // only the neighbour in the common renderer
    click(edit);
    equal(calls, 1);
    invalid();
    equal(get(source).value, roots(150));
    input(get(source), allowed);
    checkResult(allowed);
    click(confirm);
    equal(blocks(), [latex(allowed, true), text(" рядом "), latex("x=2")]);
  } finally {
    win.katex.render = render;
  }
  click(tool);
  for (let i = 0; i < 16; i++) key("sqrt");
  key("sqrt");
  invalid();
  assert(get("[data-formula-error]").textContent.includes("16"), "Нет границы визуальной глубины");
  equal(get("dialog").querySelectorAll(".te-radical").length, 16);
  click("[data-undo]");
  input(active(), "x");
  checkResult(allowed);
  click("[data-formula-cancel]");

  const flat = "x+".repeat(2000) + "x";
  click(tool);
  click("[data-source-mode]");
  assert(!win.ZadachnikDisplay.complexityError(" ".repeat(16383) + "x"), "Граница размера");
  input(get(source), flat);
  checkResult(flat);
  click(confirm);
  equal(blocks().at(-1), latex(flat, true));

  const standalone = document.createElement("iframe");
  standalone.src = "display.html";
  const loaded = new Promise(resolve => standalone.addEventListener("load", resolve, { once: true }));
  document.body.append(standalone);
  try {
    await loaded;
    const separate = standalone.contentWindow;
    assert(!separate.ZadachnikFormula, "Общий вывод загрузил редактор");
    const [before, deep, after] = separate.document.querySelectorAll("[data-task-math]");
    equal([before.dataset.mathState, deep.dataset.mathState, after.dataset.mathState], ["ok", "error", "ok"]);
    assert(deep.querySelector(".task-math-error-label").textContent.includes("16"), "Нет сообщения общего вывода");
    equal(deep.querySelector("code").textContent, roots(17));
    equal(visible(after), "(−2)2");
    assert(separate.performance.getEntriesByType("resource").every(r => new URL(r.name).origin === location.origin),
      "Внешний ресурс общего вывода");
  } finally {
    standalone.remove();
  }
});

cases.set("F-02: видимые скобки в степени во всех трёх путях редактирования", () => {
  const originals = [
    ["x+1", "{\\left(x+1\\right)}^{2}", "(x+1)2", true],
    ["-2", "{\\left(-2\\right)}^{2}", "(−2)2", true],
    ["-x", "{\\left(-x\\right)}^{2}", "(−x)2", true],
    ["2x", "{\\left(2x\\right)}^{2}", "(2x)2", true],
    ["x-3", "{\\left(x-3\\right)}^{2}", "(x−3)2", true],
    ["x", "{x}^{2}", "x2", false], ["5", "{5}^{2}", "52", false],
    ["(x+1)", "{(x+1)}^{2}", "(x+1)2", false],
    ["[x+1]", "{[x+1]}^{2}", "[x+1]2", false]
  ];
  const around = [text("Было "), latex("x^2"), text(" рядом.")];
  for (const [base, code, math, auto] of originals) {
    for (const path of ["selection", "field", "edit"]) {
      win.reopen(JSON.stringify(path === "edit" ? around : []));
      if (path === "edit") {
        click(edit);
        input(field("Основание"), base);
      } else {
        click(tool);
        if (path === "selection") {
          input(active(), base);
          active().select();
        }
        key("pow");
        if (path === "field") input(field("Основание"), base);
        input(field("Показатель"), "2");
      }
      equal(first().querySelectorAll(".te-power-paren:not([hidden])").length, auto ? 2 : 0);
      checkResult(code);
      equal(visible(get(result)), math);
      click(confirm);
      const expected = path === "edit" ? [around[0], latex(code), around[2]] : [latex(code, true)];
      equal(blocks(), expected);
      equal(visible(get(`${edit} .task-math`)), math);
      win.reopen();
      click(edit);
      checkResult(code);
      equal(visible(get(result)), math);
      click(confirm);
      equal(blocks(), expected);
    }
  }
  for (const [kind, fields, code, math] of [
    ["pow", ["x", "2"], "{\\left({x}^{2}\\right)}^{3}", "(x2)3"],
    ["frac", ["3", "4"], "{\\frac{3}{4}}^{3}", "433"],
    ["sqrt", ["9"], "{\\sqrt{9}}^{3}", "93"],
    ["abs", ["x"], "{\\left|x\\right|}^{3}", "∣x∣3"],
    ["sin", ["x"], "{\\left(\\sin\\left(x\\right)\\right)}^{3}", "(sin(x))3"],
    ["tg", ["x"], "{\\left(\\operatorname{tg}\\left(x\\right)\\right)}^{3}", "(tg(x))3"]
  ]) {
    win.reopen("[]");
    click(tool);
    key("pow");
    if (kind === "sin" || kind === "tg") click('.te-tabs button[aria-label="Функции"]');
    key(kind);
    [...get("[data-builder]").querySelectorAll("input:not(.te-gap)")].forEach((inputField, i) =>
      input(inputField, [...fields, "3"][i]));
    checkResult(code);
    equal(visible(get(result)), math);
    click(confirm);
    equal(visible(get(`${edit} .task-math`)), math);
    win.reopen();
    click(edit);
    checkResult(code);
    click(confirm);
    equal(blocks(), [latex(code, true)]);
  }
  const manual = " {-2}^2\r\n";
  win.reopen(JSON.stringify([latex(manual)]));
  click(edit);
  click("[data-source-mode]");
  click("[data-visual-mode]");
  checkResult(manual);
  equal(visible(get(result)), "−22");
  click(confirm);
  equal(blocks(), [latex(manual)]);
});

cases.set("F-03: пустые поля при смене режима и непрозрачный числитель", () => {
  for (const numerator of ["x", "P(A|B)", "a|b", "[1,2)"]) {
    win.reopen("[]");
    click(tool);
    key("frac");
    input(active(), numerator);
    invalid();
    click("[data-source-mode]");
    invalid();
    const original = `\\frac{${numerator}}{}`;
    equal(get(source).value, original);
    click(confirm);
    equal(blocks(), []);
    // Re-enter as raw LaTeX. Even if the tree cannot be decoded, explicit
    // empty arguments remain invalid.
    input(get(source), original + " ");
    invalid();
    const fixed = `\\frac{${numerator}}{2}`;
    input(get(source), fixed);
    checkResult(fixed);
    click(confirm);
    equal(blocks(), [latex(fixed, true)]);
  }
  win.reopen("[]");
  click(tool);
  click("[data-source-mode]");
  for (const invalidTemplate of [
    "\\frac{}{2}", "\\sqrt{\\frac{[1,2)}{}}", "\\sqrt[]{{x}}", "\\sqrt[{}]{x}",
    "\\sqrt[3]{}", "{x}^{}", "{}^{2}", "{x}_{}", "\\log_{}\\left(x\\right)",
    "\\log_{2}\\left(\\right)", "\\sin\\left(\\right)", "\\tg\\left(\\right)",
    "\\left(\\right)", "\\left[\\right]", "\\left|\\right|", "\\left[;\\,x\\right)",
    "\\left[x;\\,\\right)", "\\begin{cases}{x=1}\\\\{}\\end{cases}",
    "\\begin{cases}{}\\\\{\\sum_{k=1}^n k}\\end{cases}"
  ]) {
    input(get(source), invalidTemplate);
    invalid();
    assert(get("[data-formula-error]").textContent.includes("Заполните"), invalidTemplate);
  }
  click("[data-formula-cancel]");
  const opaque = "{}^{14}\\mathrm{C} + \\sum_{k=1}^n k";
  win.reopen(JSON.stringify([latex(opaque)]));
  click(edit);
  checkResult(opaque);
  click(confirm);
  equal(blocks(), [latex(opaque)]);
});

cases.set("F-04: буквальные разделители под корнем после пересоздания из v1", () => {
  for (const [value, math] of [
    ["||x||", "∣∣x∣∣"], ["a||b", "a∣∣b"], ["P(A|B)", "P(A∣B)"], ["f()", "f()"], ["[1,2)", "[1,2)"]
  ]) {
    win.reopen("[]");
    click(tool);
    key("sqrt");
    input(field("Под корнем"), value);
    const code = `\\sqrt{${value}}`;
    checkResult(code);
    equal(visible(get(result)), math);
    click(confirm);
    const before = raw();
    equal(blocks(), [latex(code, true)]);
    win.reopen();
    click(edit);
    checkResult(code);
    equal(visible(get(result)), math);
    if (!get("[data-visual]").hidden) {
      assert(!get(".te-builder input[aria-invalid]"), "Появилось искусственное пустое поле");
    } else {
      assert(!get("[data-manual-note]").hidden, "Нет объяснения");
    }
    click(confirm);
    equal(raw(), before);
  }
});

cases.set("N-02: видимое поле ошибки, обновление атрибутов и независимые редакторы", () => {
  win.reopen("[]");
  const checkLink = (element, root = first()) => {
    const error = get("[data-formula-error]", root);
    equal(element.getAttribute("aria-invalid"), "true");
    equal(element.getAttribute("aria-describedby"), error.id);
    assert(!element.closest("[hidden]") && !error.hidden, "Сообщение или поле скрыто");
    return error.id;
  };
  click(tool);
  key("frac");
  key("sqrt");
  const radicand = field("Под корнем");
  const id = checkLink(radicand);
  assert(!get(source).hasAttribute("aria-invalid"), "Ошибка назначена скрытому LaTeX");
  input(radicand, "x");
  assert(!radicand.hasAttribute("aria-invalid") && !radicand.hasAttribute("aria-describedby"), "Старая ошибка");
  const denominator = field("Знаменатель");
  equal(checkLink(denominator), id);
  input(denominator, "2");
  assert(!first().querySelector("dialog [aria-invalid], dialog input[aria-describedby]"), "Ошибка осталась");
  input(denominator, "");
  click("[data-source-mode]");
  equal(checkLink(get(source)), id);
  assert(!denominator.hasAttribute("aria-invalid"), "Ошибка осталась на скрытом поле");
  click("[data-formula-cancel]");
  click(tool, other());
  click('[data-key="frac"]', other());
  assert(checkLink(get('input[aria-label="Числитель"]', other()), other()) !== id, "Общий id");
  assert(get("[data-formula-error]").hidden, "Изменилось сообщение соседнего редактора");
});

window.addEventListener("load", async () => {
  const results = document.querySelector("#results");
  for (const [name, run] of cases) {
    try {
      await run();
      results.textContent += `PASS ${name}\n`;
    } catch (error) {
      results.textContent += `FAIL ${name}: ${error.stack || error.message}\n`;
    } finally {
      doc().querySelector("dialog[open] [data-formula-cancel]")?.click();
    }
  }
  results.dataset.complete = "true";
});
