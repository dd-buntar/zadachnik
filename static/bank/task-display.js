(function () {
  "use strict";

  var MATH_SELECTOR = "[data-task-math]";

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

  function showError(element, latex) {
    element.classList.remove("task-math--scroll");
    element.classList.add("task-math--error");
    element.setAttribute("data-math-state", "error");
    element.textContent = "";

    var label = document.createElement("span");
    label.className = "task-math-error-label";
    label.textContent = "Ошибка формулы";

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
      showError(element, latex);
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
    render: render,
    refit: refit,
    renderFormula: renderFormula
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
