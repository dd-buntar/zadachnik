(function () {
  "use strict";

  var MATH_SELECTOR = "[data-task-math]";
  var MAX_DEPTH = 16;
  var MAX_SOURCE_LENGTH = 16384;
  var DEPTH_ERROR = "Формула слишком глубоко вложена. Используйте не более " + MAX_DEPTH +
    " уровней и разделите сложное выражение.";
  var MACRO_CONTROLS = /^\\(?:[gex]?def|let|futurelet|global|long|(?:new|renew|provide)command|expandafter|noexpand|csname|endcsname|@.*)$/;
  var RAW_ARGUMENT = /^\\(?:href|url|includegraphics|htmlClass|htmlId|htmlStyle|htmlData)$/;
  // These declarations can wrap the rest of the current group, including
  // following declarations and explicit groups.
  var DECLARATIONS = /^(?:\\(?:color|tiny|sixptsize|scriptsize|footnotesize|small|normalsize|large|Large|LARGE|huge|Huge|(?:display|text|script|scriptscript)style|rm|sf|tt|bf|it|cal))$/;
  var SCOPES = { "{": "}", "\\begin": "\\end", "\\left": "\\right",
    "\\begingroup": "\\endgroup", "\\bgroup": "\\egroup" };
  var DELIMITER = /^(?:[()[\]|.<>\/]|\\(?:[{}|]|langle|rangle|lbrace|rbrace|lvert|rvert|lVert|rVert|vert|Vert|lfloor|rfloor|lceil|rceil|lbrack|rbrack|lparen|rparen|backslash|uparrow|downarrow|updownarrow|Uparrow|Downarrow|Updownarrow))$/;

  function complexityError(latex) {
    if (latex.length > MAX_SOURCE_LENGTH) {
      return "Запись формулы слишком длинная для отображения (предел — " + MAX_SOURCE_LENGTH + " знаков).";
    }

    // Scan without recursion or expansion. In addition to explicit groups,
    // count unbraced chains and cumulative declarations in active scopes.
    // Mismatched closers cannot remove a scope from the budget.
    var tokens = /\\verb\*([\s\S]).*?\1|\\verb([^*a-zA-Z]).*?\2|\\[a-zA-Z@]+|\\[\s\S]|%[^\n]*|\S/g;
    var stack = [{ close: "", cost: 0 }];
    var depth = 0;
    var prefix = 0;
    var accents = 0;
    var comments = 0;
    var hasPercent = false;
    var hasRawArgument = false;
    var delimiter = false;
    for (var match of latex.matchAll(tokens)) {
      var token = match[0];
      if (token.startsWith("%")) {
        hasPercent = true;
        if (++comments > MAX_DEPTH) return DEPTH_ERROR;
        continue;
      }
      comments = 0;
      if (RAW_ARGUMENT.test(token)) hasRawArgument = true;
      // Combining accents can build recursive nodes without any TeX command.
      if (/^\p{M}$/u.test(token)) {
        if (depth + prefix + ++accents > MAX_DEPTH) return DEPTH_ERROR;
        continue;
      }
      accents = 0;
      if (delimiter) {
        delimiter = false;
        if (DELIMITER.test(token)) continue;
      }
      if (MACRO_CONTROLS.test(token)) {
        return "Формулы с определением или управлением раскрытием макросов не поддерживаются.";
      }
      var top = stack[stack.length - 1];
      if (token === top.close) {
        delimiter = token === "\\right";
        depth -= stack.pop().cost;
        prefix = 0;
        continue;
      }
      var close = token === "[" && prefix ? "]" : SCOPES[token];
      if (close) {
        delimiter = token === "\\left";
        var cost = 1 + (delimiter || token === "\\begin" ? prefix : Math.max(0, prefix - 1));
        stack.push({ close: close, cost: cost });
        depth += cost;
        prefix = 0;
      } else if (DECLARATIONS.test(token)) {
        top.cost += prefix + 1;
        depth += prefix + 1;
        prefix = 0;
      } else {
        prefix = /^\\[a-zA-Z@]+$|^[\^_]$/.test(token) ? prefix + 1 : 0;
      }
      if (depth + prefix > MAX_DEPTH) return DEPTH_ERROR;
    }
    // URL and raw arguments change the meaning of '%' while being scanned.
    // Do not pass an ambiguous comment/argument boundary to the renderer.
    return hasRawArgument && hasPercent
      ? "Экранируйте знак процента (\\%) в формуле со ссылкой или HTML-командой." : "";
  }

  function fitInlineMath(element) {
    if (!element.classList.contains("task-math--inline")) {
      return;
    }
    if (element.getAttribute("data-math-state") !== "ok") {
      return;
    }
    var blocks = element.closest(".task-blocks");
    if (!blocks) {
      return;
    }
    var available = blocks.clientWidth;
    if (!available) {
      return;
    }
    var formula = element.querySelector(".katex");
    if (!formula) {
      return;
    }
    if (formula.getBoundingClientRect().width > available + 0.5) {
      element.classList.add("task-math--scroll");
    } else {
      element.classList.remove("task-math--scroll");
    }
  }

  function fitInlineMathIn(root) {
    var scope = root || document;
    var nodes = scope.querySelectorAll
      ? scope.querySelectorAll(".task-math--inline")
      : [];
    for (var index = 0; index < nodes.length; index += 1) {
      fitInlineMath(nodes[index]);
    }
  }

  function renderFormula(latex, target, displayMode) {
    var issue = complexityError(latex);
    if (issue) {
      var error = new RangeError(issue);
      error.formulaComplexity = true;
      throw error;
    }
    if (!window.katex || typeof window.katex.render !== "function") {
      throw new Error("Библиотека KaTeX не загружена.");
    }
    window.katex.render(latex, target, {
      displayMode: displayMode,
      throwOnError: true,
      trust: false,
      output: "htmlAndMathml",
      maxExpand: 1000,
      maxSize: 10,
      globalGroup: false,
      macros: {}
    });
  }

  function showError(element, latex, reason) {
    element.classList.remove("task-math--scroll");
    element.classList.add("task-math--error");
    element.setAttribute("data-math-state", "error");
    element.textContent = "";

    var label = document.createElement("span");
    label.className = "task-math-error-label";
    label.textContent = reason || "Ошибка формулы";

    var source = document.createElement("code");
    source.className = "task-math-source";
    source.textContent = latex;

    element.appendChild(label);
    element.appendChild(document.createTextNode(" "));
    element.appendChild(source);
  }

  function renderOne(element) {
    if (element.getAttribute("data-math-state") === "ok") {
      return;
    }

    var latex = element.getAttribute("data-latex");
    if (typeof latex !== "string" || latex.length === 0) {
      return;
    }

    var displayMode = element.getAttribute("data-display") === "true";
    if (!window.katex || typeof window.katex.render !== "function") {
      showError(element, latex);
      return;
    }

    var target = document.createElement("span");
    try {
      renderFormula(latex, target, displayMode);
    } catch (error) {
      showError(element, latex, error.formulaComplexity ? error.message : "");
      return;
    }

    element.classList.remove("task-math--error");
    element.classList.remove("task-math--scroll");
    element.replaceChildren(target);
    element.setAttribute("data-math-state", "ok");
    fitInlineMath(element);
  }

  function render(root) {
    var scope = root || document;
    if (scope.nodeType === 1 && scope.matches && scope.matches(MATH_SELECTOR)) {
      renderOne(scope);
    }
    var nodes = scope.querySelectorAll
      ? scope.querySelectorAll(MATH_SELECTOR)
      : [];
    for (var index = 0; index < nodes.length; index += 1) {
      renderOne(nodes[index]);
    }
    fitInlineMathIn(scope);
  }

  function createBlocks(blocks, template) {
    var container = template.content.firstElementChild.cloneNode(false);
    for (var block of blocks) {
      var node;
      if (block.type === "text") {
        node = template.content.querySelector(".task-text").cloneNode(true);
        node.textContent = block.value;
      } else if (block.type === "latex") {
        var mode = block.display ? "display" : "inline";
        node = template.content.querySelector(".task-math--" + mode).cloneNode(true);
        node.dataset.latex = block.value;
        node.firstElementChild.textContent = block.value;
      } else if (block.type === "image") {
        node = template.content.querySelector(".task-image").cloneNode(true);
        node.removeAttribute("data-image-slot");
        const image = node.firstElementChild;
        var unavailable = function () {
          var label = document.createElement("span");
          label.textContent = "Рисунок недоступен.";
          image.replaceWith(label);
        };
        if (block.src) {
          image.addEventListener("error", unavailable, { once: true });
          image.src = block.src;
          image.alt = block.alt;
        } else {
          unavailable();
        }
      }
      container.appendChild(node);
    }
    return container;
  }

  function refit() {
    fitInlineMathIn(document);
  }

  function init() {
    render(document);
    refit();
    if (document.fonts && document.fonts.addEventListener) {
      document.fonts.addEventListener("loadingdone", refit);
    }
    if (
      document.fonts &&
      document.fonts.ready &&
      typeof document.fonts.ready.then === "function"
    ) {
      document.fonts.ready.then(refit);
    }
    window.addEventListener("resize", refit);
    window.addEventListener("load", refit);
  }

  window.ZadachnikDisplay = {
    createBlocks: createBlocks,
    render: render,
    refit: refit,
    complexityError: complexityError,
    maxDepth: MAX_DEPTH,
    depthError: DEPTH_ERROR,
    renderFormula: renderFormula
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
