(function () {
  "use strict";

  var ICON_PATHS = {
    up: "M5 15l7-7 7 7",
    down: "M5 9l7 7 7-7",
    del: "M4 6h16M9 6V3h6v3m-9 0 1 15h10l1-15M10 10v7m4-7v7"
  };

  var instanceCounter = 0;

  function makeIcon(name) {
    var ns = "http://www.w3.org/2000/svg";
    var svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    svg.setAttribute("class", "te-icon");
    var path = document.createElementNS(ns, "path");
    path.setAttribute("d", ICON_PATHS[name]);
    svg.appendChild(path);
    return svg;
  }

  function autoGrow(textarea) {
    textarea.style.height = "auto";
    var height = Math.max(textarea.scrollHeight + 2, 44);
    textarea.style.height = height + "px";
  }

  // textarea indices count each CRLF as one code unit; the v1 source counts two.
  function sourceOffset(source, offset) {
    var index = 0;
    for (var position = 0; position < offset; position += 1) {
      if (source[index] === "\r" && source[index + 1] === "\n") {
        index += 1;
      }
      index += 1;
    }
    return index;
  }

  function editTextareaSource(source, textarea, selection) {
    var previous = source.replace(/\r\n?/g, "\n");
    var next = textarea.value;
    if (previous === next) {
      return source;
    }
    // Keep the unchanged prefix and suffix in their original line endings.
    // The caret limits the prefix when an edit inserts repeated characters.
    var start = 0;
    var limit = Math.min(previous.length, next.length, textarea.selectionStart);
    if (selection) {
      limit = Math.min(limit, selection.start);
    }
    while (start < limit && previous[start] === next[start]) {
      start += 1;
    }
    var oldEnd = previous.length;
    var newEnd = next.length;
    var suffixLimit = Math.max(start, textarea.selectionEnd);
    var oldLimit = selection ? Math.max(start, selection.end) : start;
    while (oldEnd > oldLimit && newEnd > suffixLimit &&
           previous[oldEnd - 1] === next[newEnd - 1]) {
      oldEnd -= 1;
      newEnd -= 1;
    }
    var left = source.slice(0, sourceOffset(source, start));
    var inserted = next.slice(start, newEnd);
    var right = source.slice(sourceOffset(source, oldEnd));
    if (left.endsWith("\r") && (inserted || right).startsWith("\n")) {
      // Do not merge two logical line breaks into one CRLF at the edit boundary.
      if (inserted) {
        inserted = "\r" + inserted;
      } else {
        left += "\n";
      }
    }
    return left + inserted + right;
  }

  function bindTextareaInput(textarea, block, field, onInput) {
    var selection;
    textarea.value = block[field];
    textarea.addEventListener("beforeinput", function () {
      selection = { start: textarea.selectionStart, end: textarea.selectionEnd };
    });
    textarea.addEventListener("input", function () {
      block[field] = editTextareaSource(block[field], textarea, selection);
      selection = null;
      onInput();
    });
  }

  function isBlockString(value) {
    return typeof value === "string" && !/[\uD800-\uDFFF]/u.test(value);
  }

  function createMathSpan(latex, display) {
    var span = document.createElement("span");
    span.className = "task-math task-math--" + (display ? "display" : "inline");
    span.setAttribute("data-task-math", "");
    span.setAttribute("data-display", display ? "true" : "false");
    span.setAttribute("data-math-state", "pending");
    span.setAttribute("data-latex", latex);

    var source = document.createElement("code");
    source.className = "task-math-source";
    source.textContent = latex;
    span.appendChild(source);
    return span;
  }

  function readImageSources(root) {
    var author = root.closest("[data-task-form]");
    var source = author && author.querySelector("#task-image-sources");
    try {
      return source ? JSON.parse(source.textContent) || {} : {};
    } catch (error) {
      return {};
    }
  }

  function releasePreviewUrl(block) {
    if (
      block.previewUrl &&
      window.URL &&
      typeof window.URL.revokeObjectURL === "function"
    ) {
      try {
        window.URL.revokeObjectURL(block.previewUrl);
      } catch (error) {
        // The preview URL can already be released by the browser.
      }
    }
    block.previewUrl = null;
  }

  function releaseImageFile(block) {
    releasePreviewUrl(block);
    block.file = null;
  }

  function imageFigureState(block) {
    if (block.file) {
      return "selected";
    }
    return block.slot ? "saved" : "new";
  }

  function showImageUnavailable(figure) {
    figure.replaceChildren();
    figure.setAttribute("data-image-unavailable", "");
    figure.textContent = "Рисунок недоступен.";
  }

  function createImageElement(figure, src, block, marker) {
    var image = document.createElement("img");
    image.className = "te-image-preview";
    image.src = src;
    image.alt = block.alt;
    image.setAttribute(marker, "");
    image.addEventListener("error", function () {
      if (figure.contains(image)) {
        showImageUnavailable(figure);
      }
    });
    figure.appendChild(image);
  }

  function imageSource(block, sources) {
    if (block.file || block.replacementExpected) {
      return block.previewUrl;
    }
    return block.slot && Object.prototype.hasOwnProperty.call(sources, block.slot)
      ? sources[block.slot] : null;
  }

  function fillImageFigure(figure, block, sources) {
    figure.replaceChildren();
    figure.className = "te-image-placeholder";
    figure.setAttribute("data-image-slot", block.slot);
    figure.setAttribute("data-image-state", imageFigureState(block));
    figure.removeAttribute("data-image-unavailable");
    var source = imageSource(block, sources);
    if (typeof source === "string" && source) {
      createImageElement(figure, source, block, block.file ? "data-image-preview" : "data-image-source");
    } else if (block.file || block.replacementExpected || block.slot) {
      showImageUnavailable(figure);
    }
    return figure;
  }

  function createImageFigure(block, sources) {
    var figure = document.createElement("figure");
    return fillImageFigure(figure, block, sources);
  }

  function createPreviewEmpty() {
    var empty = document.createElement("span");
    empty.className = "te-preview-empty";
    empty.textContent = "Введите формулу, чтобы увидеть результат.";
    return empty;
  }

  function BlockEditor(root) {
    this.root = root;
    this.imageSources = readImageSources(root);
    this.blist = root.querySelector("[data-blocks]");
    this.payload = root.querySelector("[data-payload]");
    this.hint = root.querySelector("[data-hint]");
    this.toggle = root.querySelector('[data-action="toggle-blocks"]');
    this.dialog = root.querySelector("[data-formula-dialog]");
    this.dialogTitle = root.querySelector("[data-dialog-title]");
    this.form = root.querySelector("[data-formula-form]");
    this.source = root.querySelector("[data-formula-source]");
    this.fieldError = root.querySelector("[data-formula-error]");
    this.preview = root.querySelector("[data-formula-preview]");
    this.confirm = root.querySelector("[data-formula-confirm]");
    this.cancel = root.querySelector("[data-formula-cancel]");
    this.radioInline = root.querySelector("[data-placement-inline]");
    this.radioDisplay = root.querySelector("[data-placement-display]");

    this.instanceId = instanceCounter += 1;
    this.assignUniqueIds();
    this.blockCounter = 0;
    this.blocks = [];
    this.mode = "collapsed";
    this.toolbarText = null;
    this.dialogState = null;
    this.pendingFocus = null;
    this.textareas = Object.create(null);

    var initialError = root.querySelector("[data-initial-error]");
    if (!initialError.hidden) {
      this.lockInitialData(initialError, initialError.textContent);
      return;
    }
    try {
      this.blocks = this.loadBlocks();
    } catch (error) {
      if (!(error instanceof SyntaxError)) {
        throw error;
      }
      this.lockInitialData(initialError, "Не удалось открыть условие: " + error.message +
        " Восстановите данные перед отправкой формы.");
      return;
    }
    this.bind();
    this.render();
  }

  BlockEditor.prototype.assignUniqueIds = function () {
    var suffix = String(this.instanceId);
    if (this.hint) {
      this.hint.id = "te-hint-" + suffix;
    }
    if (this.fieldError) {
      this.fieldError.id = "te-error-" + suffix;
    }
    if (this.dialogTitle) {
      this.dialogTitle.id = "te-dialog-title-" + suffix;
      if (this.dialog) {
        this.dialog.setAttribute("aria-labelledby", this.dialogTitle.id);
      }
    }
    var radioName = "placement-" + suffix;
    if (this.radioInline) {
      this.radioInline.name = radioName;
    }
    if (this.radioDisplay) {
      this.radioDisplay.name = radioName;
    }
  };

  BlockEditor.prototype.newId = function () {
    this.blockCounter += 1;
    return "te-" + this.instanceId + "-" + this.blockCounter;
  };

  BlockEditor.prototype.getBlock = function (blockId) {
    for (var i = 0; i < this.blocks.length; i += 1) {
      if (this.blocks[i].id === blockId) {
        return this.blocks[i];
      }
    }
    return null;
  };

  BlockEditor.prototype.indexOfBlock = function (blockId) {
    for (var i = 0; i < this.blocks.length; i += 1) {
      if (this.blocks[i].id === blockId) {
        return i;
      }
    }
    return -1;
  };

  BlockEditor.prototype.loadBlocks = function () {
    var data;
    try {
      data = JSON.parse(this.payload.value);
    } catch (error) {
      if (!(error instanceof SyntaxError)) {
        throw error;
      }
      throw new SyntaxError("начальные данные содержат некорректный JSON.");
    }
    if (!Array.isArray(data)) {
      throw new SyntaxError("ожидается список блоков.");
    }

    var blocks = [];
    for (var i = 0; i < data.length; i += 1) {
      var item = data[i];
      var fields = item && typeof item === "object" && !Array.isArray(item)
        ? Object.keys(item).length : 0;
      if (fields === 2 && item.type === "text" && isBlockString(item.value)) {
        if (item.value !== "") {
          blocks.push({ id: this.newId(), type: "text", value: item.value });
        }
      } else if (fields === 3 && item.type === "latex" &&
                 isBlockString(item.value) && typeof item.display === "boolean") {
        blocks.push({ id: this.newId(), type: "latex", value: item.value, display: item.display });
      } else if (fields === 3 && item.type === "image" &&
                 isBlockString(item.slot) && isBlockString(item.alt)) {
        blocks.push({
          id: this.newId(),
          type: "image",
          slot: item.slot,
          alt: item.alt,
          file: null,
          previewUrl: null
        });
      } else {
        throw new SyntaxError("блок №" + (i + 1) + " повреждён или не поддерживается.");
      }
    }

    return blocks;
  };

  BlockEditor.prototype.lockInitialData = function (message, text) {
    message.textContent = text;
    message.hidden = false;
    this.payload.disabled = true;
    this.root.querySelectorAll("button").forEach(function (button) {
      button.disabled = true;
    });
    if (this.payload.form) {
      var root = this.root;
      this.payload.form.addEventListener("submit", function (event) {
        if (!root.isConnected || root.closest("[hidden]")) {
          return;
        }
        event.preventDefault();
        event.stopImmediatePropagation();
        message.focus();
      }, true);
    }
  };

  BlockEditor.prototype.bind = function () {
    var self = this;
    var addText = this.root.querySelector('[data-action="add-text"]');
    var addFormula = this.root.querySelector('[data-action="add-formula"]');
    var addImage = this.root.querySelector('[data-action="add-image"]');

    if (addText) {
      addText.addEventListener("mousedown", function (event) {
        event.preventDefault();
      });
      addText.addEventListener("click", function () {
        self.addText();
      });
    }
    if (addImage) {
      addImage.addEventListener("mousedown", function (event) {
        event.preventDefault();
      });
      addImage.addEventListener("click", function () {
        self.addImage();
      });
    }
    if (addFormula) {
      addFormula.addEventListener("mousedown", function (event) {
        event.preventDefault();
      });
      addFormula.addEventListener("click", function () {
        self.addFormula(addFormula);
      });
      addFormula.addEventListener("focusout", function () {
        self.toolbarText = null;
      });
    }

    this.toggle.addEventListener("click", function () {
      self.toggleMode();
    });

    this.root.addEventListener("keydown", function (event) {
      if (
        event.altKey &&
        !event.ctrlKey &&
        !event.metaKey &&
        (event.code === "Equal" || event.key === "=")
      ) {
        if (self.dialog && self.dialog.open) {
          return;
        }
        event.preventDefault();
        self.addFormula(addFormula);
      }
    });

    this.builder = window.ZadachnikFormula.builder(this.dialog, function () {
      self.updatePreview();
    });
    this.radioInline.addEventListener("change", function () {
      self.updatePreview();
    });
    this.radioDisplay.addEventListener("change", function () {
      self.updatePreview();
    });
    this.confirm.addEventListener("click", function () {
      self.confirmFormula();
    });
    if (this.cancel) {
      this.cancel.addEventListener("click", function () {
        self.cancelFormula();
      });
    }
    this.dialog.querySelector("[data-formula-close]").addEventListener("click", function () {
      self.cancelFormula();
    });
    this.dialog.addEventListener("keydown", function (event) {
      if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
        event.preventDefault();
        self.confirmFormula();
      }
    });

    this.dialog.addEventListener("cancel", function (event) {
      event.preventDefault();
      self.cancelFormula();
    });
    this.dialog.addEventListener("close", function () {
      if (!self.dialog.open && self.dialogState) {
        self.cancelFormula();
      }
    });
    this.dialog.addEventListener("click", function (event) {
      if (event.target === self.dialog) {
        self.cancelFormula();
      }
    });
  };

  BlockEditor.prototype.ownsTextTarget = function (target) {
    return target && this.textareas[target.block.id] === target.textarea &&
      this.getBlock(target.block.id) === target.block &&
      this.blist.contains(target.textarea) && target.value === target.block.value;
  };

  BlockEditor.prototype.currentTextTarget = function (opener) {
    var focused = document.activeElement;
    var textarea = focused === opener ? this.toolbarText : focused;
    var row = textarea && textarea.closest("[data-block-id]");
    var block = row && this.getBlock(row.dataset.blockId);
    if (!block || block.type !== "text" || this.textareas[block.id] !== textarea ||
        !this.blist.contains(textarea) || textarea.value !== block.value.replace(/\r\n?/g, "\n")) {
      return null;
    }
    return {
      block: block,
      textarea: textarea,
      value: block.value,
      start: textarea.selectionStart,
      end: textarea.selectionEnd,
      direction: textarea.selectionDirection
    };
  };

  BlockEditor.prototype.serialize = function (forPreview) {
    var result = [];
    for (var i = 0; i < this.blocks.length; i += 1) {
      var block = this.blocks[i];
      if (block.type === "text") {
        if (block.value === "") {
          continue;
        }
        result.push({ type: "text", value: block.value });
      } else if (block.type === "latex") {
        result.push({
          type: "latex",
          value: block.value,
          display: block.display === true
        });
      } else if (block.type === "image") {
        var alt = block.alt.trim() === "" ? "" : block.alt;
        result.push(forPreview
          ? { type: "image", alt: alt, src: imageSource(block, this.imageSources) }
          : { type: "image", slot: block.slot, alt: alt });
      }
    }
    return result;
  };

  BlockEditor.prototype.collectReplacementSlots = function () {
    var result = [];
    for (var i = 0; i < this.blocks.length; i += 1) {
      var block = this.blocks[i];
      if (block.type === "image" && block.replacementExpected) {
        result.push(block.slot);
      }
    }
    return result;
  };

  BlockEditor.prototype.collectFiles = function () {
    var result = [];
    var serializedIndex = 0;
    for (var i = 0; i < this.blocks.length; i += 1) {
      var block = this.blocks[i];
      if (block.type === "text") {
        if (block.value === "") {
          continue;
        }
        serializedIndex += 1;
      } else if (block.type === "latex") {
        serializedIndex += 1;
      } else if (block.type === "image") {
        if (block.file) {
          result.push({ index: serializedIndex, file: block.file });
        }
        serializedIndex += 1;
      }
    }
    return result;
  };

  BlockEditor.prototype.updatePayload = function () {
    if (this.payload) {
      this.payload.value = JSON.stringify(this.serialize());
      this.notifyEdit();
    }
  };

  BlockEditor.prototype.notifyEdit = function () {
    this.root.dispatchEvent(new CustomEvent("task-editor:edit", { bubbles: true }));
  };

  BlockEditor.prototype.updateHint = function () {
    var issueIndexes = [];
    for (var i = 0; i < this.blocks.length; i += 1) {
      var block = this.blocks[i];
      if (
        block.type === "text" &&
        block.value.length > 0 &&
        block.value.trim() === ""
      ) {
        issueIndexes.push(i);
      }
    }

    if (!issueIndexes.length) {
      this.hint.hidden = true;
      this.hint.textContent = "";
    } else {
      var betweenFormulas = false;
      for (var issue = 0; issue < issueIndexes.length; issue += 1) {
        var at = issueIndexes[issue];
        var previous = this.blocks[at - 1];
        var next = this.blocks[at + 1];
        if (
          previous &&
          next &&
          previous.type === "latex" &&
          next.type === "latex"
        ) {
          betweenFormulas = true;
          break;
        }
      }
      var message = betweenFormulas
        ? "Между формулами остались только пробелы или переносы строк. " +
          "Их нельзя сохранить отдельным блоком: добавьте слова в этот фрагмент или удалите его."
        : "В текстовом фрагменте остались только пробелы или переносы строк. " +
          "Добавьте слова или удалите этот фрагмент: пустой текст не сохраняется отдельным блоком.";
      if (issueIndexes.length > 1) {
        message += " Таких фрагментов: " + issueIndexes.length + ".";
      }
      this.hint.textContent = message;
      this.hint.hidden = false;
    }

    var nodes = this.blist.querySelectorAll("[data-block-id]");
    for (var n = 0; n < nodes.length; n += 1) {
      var node = nodes[n];
      var nodeId = node.getAttribute("data-block-id");
      var nodeBlock = this.getBlock(nodeId);
      var invalid =
        nodeBlock &&
        nodeBlock.type === "text" &&
        nodeBlock.value.length > 0 &&
        nodeBlock.value.trim() === "";
      node.setAttribute("data-warning", invalid ? "true" : "false");
      var textarea = this.textareas[nodeId];
      if (textarea) {
        if (invalid) {
          textarea.setAttribute("aria-invalid", "true");
          if (this.hint.id) {
            textarea.setAttribute("aria-describedby", this.hint.id);
          }
        } else {
          textarea.removeAttribute("aria-invalid");
          textarea.removeAttribute("aria-describedby");
        }
      }
    }
  };

  BlockEditor.prototype.renderMath = function (scope) {
    if (
      window.ZadachnikDisplay &&
      typeof window.ZadachnikDisplay.render === "function"
    ) {
      window.ZadachnikDisplay.render(scope || this.blist);
    }
  };

  BlockEditor.prototype.updateToggle = function () {
    var expanded = this.mode === "expanded";
    this.toggle.textContent = expanded
      ? "Собрать строку"
      : "Развернуть блоки для правки";
    this.toggle.setAttribute("aria-expanded", expanded ? "true" : "false");
  };

  BlockEditor.prototype.render = function () {
    this.toolbarText = null;
    this.textareas = Object.create(null);
    this.root.classList.toggle("te-expanded", this.mode === "expanded");
    this.blist.setAttribute("data-mode", this.mode);

    if (this.mode === "expanded") {
      this.renderExpanded();
    } else {
      this.renderCollapsed();
    }

    this.updateToggle();
    this.renderMath();
    this.updatePayload();
    this.updateHint();
    this.applyPendingFocus();
  };

  BlockEditor.prototype.createRunText = function (block) {
    var self = this;
    var button = document.createElement("button");
    button.type = "button";
    button.className = "te-run-text";
    button.textContent = block.value;
    button.setAttribute("data-edit-text", block.id);
    button.setAttribute("title", "Нажмите, чтобы изменить текст");
    button.addEventListener("click", function () {
      self.expandAndFocusText(block.id);
    });
    return button;
  };

  BlockEditor.prototype.createRunFormula = function (block) {
    var self = this;
    var button = document.createElement("button");
    button.type = "button";
    button.className = "te-run-formula";
    button.setAttribute("data-edit-formula", block.id);
    button.setAttribute("aria-label", "Изменить формулу");
    button.setAttribute("title", "Изменить формулу");
    button.appendChild(createMathSpan(block.value, false));
    button.addEventListener("click", function () {
      self.openEditDialog(block.id, button);
    });
    return button;
  };

  BlockEditor.prototype.createImagePlaceholder = function (block) {
    return createImageFigure(block, this.imageSources);
  };

  BlockEditor.prototype.renderCollapsed = function () {
    var self = this;
    var fragment = document.createDocumentFragment();
    var blocks = this.blocks;
    var i = 0;

    while (i < blocks.length) {
      var block = blocks[i];
      if (
        block.type === "text" ||
        (block.type === "latex" && !block.display)
      ) {
        var group = [];
        while (
          i < blocks.length &&
          (blocks[i].type === "text" ||
            (blocks[i].type === "latex" && !blocks[i].display))
        ) {
          group.push(blocks[i]);
          i += 1;
        }

        var run = document.createElement("div");
        run.className = "te-run task-blocks";
        for (var g = 0; g < group.length; g += 1) {
          var item = group[g];
          if (item.type === "latex") {
            run.appendChild(this.createRunFormula(item));
          } else if (item.value !== "") {
            run.appendChild(this.createRunText(item));
          }
        }
        if (run.childNodes.length) {
          fragment.appendChild(run);
        }
      } else if (block.type === "latex" && block.display) {
        var row = document.createElement("div");
        row.className = "te-display-block";
        var button = document.createElement("button");
        button.type = "button";
        button.className = "te-display-formula task-blocks";
        button.setAttribute("data-edit-formula", block.id);
        button.setAttribute("aria-label", "Изменить формулу");
        button.setAttribute("title", "Изменить формулу");
        button.appendChild(createMathSpan(block.value, true));
        (function (blockId) {
          button.addEventListener("click", function () {
            self.openEditDialog(blockId, this);
          });
        })(block.id);
        row.appendChild(button);
        fragment.appendChild(row);
        i += 1;
      } else if (block.type === "image") {
        fragment.appendChild(this.createImagePlaceholder(block));
        i += 1;
      } else {
        i += 1;
      }
    }

    this.blist.replaceChildren(fragment);
  };

  BlockEditor.prototype.createBarButton = function (op, label, iconName, disabled, handler) {
    var button = document.createElement("button");
    button.type = "button";
    button.className = "te-bar-button";
    button.setAttribute("data-op", op);
    button.setAttribute("aria-label", label);
    button.setAttribute("title", label);
    button.appendChild(makeIcon(iconName));
    if (disabled) {
      button.disabled = true;
    }
    button.addEventListener("click", handler);
    return button;
  };

  BlockEditor.prototype.createBar = function (blockId, index) {
    var self = this;
    var bar = document.createElement("div");
    bar.className = "te-bar";

    bar.appendChild(
      this.createBarButton("up", "Переместить выше", "up", index === 0, function () {
        self.move(index, -1);
      })
    );
    bar.appendChild(
      this.createBarButton(
        "down",
        "Переместить ниже",
        "down",
        index === this.blocks.length - 1,
        function () {
          self.move(index, 1);
        }
      )
    );
    bar.appendChild(
      this.createBarButton("del", "Удалить", "del", false, function () {
        self.remove(index);
      })
    );
    return bar;
  };

  BlockEditor.prototype.createExpandedBlock = function (block, index) {
    var self = this;
    var wrapper = document.createElement("div");
    wrapper.className = "te-block te-block--" + block.type;
    wrapper.setAttribute("data-block-id", block.id);

    var main = document.createElement("div");
    main.className = "te-block-main";

    if (block.type === "text") {
      var textarea = document.createElement("textarea");
      textarea.className = "te-textarea";
      textarea.rows = 1;
      textarea.placeholder = "Введите текст условия…";
      textarea.setAttribute("aria-label", "Текст условия, блок " + (index + 1));
      bindTextareaInput(textarea, block, "value", function () {
        autoGrow(textarea);
        self.updatePayload();
        self.updateHint();
      });
      textarea.addEventListener("focusout", function (event) {
        var formulaTool = self.root.querySelector('[data-action="add-formula"]');
        self.toolbarText = event.relatedTarget === formulaTool ? textarea : null;
      });
      this.textareas[block.id] = textarea;
      main.appendChild(textarea);
    } else if (block.type === "latex") {
      var formulaButton = document.createElement("button");
      formulaButton.type = "button";
      formulaButton.className = "te-formula-button task-blocks";
      formulaButton.setAttribute("data-edit-formula", block.id);
      formulaButton.setAttribute("aria-label", "Изменить формулу");
      formulaButton.setAttribute("title", "Изменить формулу");
      formulaButton.appendChild(createMathSpan(block.value, block.display === true));
      formulaButton.addEventListener("click", function () {
        self.openEditDialog(block.id, formulaButton);
      });
      main.appendChild(formulaButton);
    } else if (block.type === "image") {
      var imageBox = document.createElement("div");
      imageBox.className = "te-image-editor";

      var figure = createImageFigure(block, this.imageSources);
      imageBox.appendChild(figure);

      var fileLabel = document.createElement("label");
      fileLabel.className = "te-file-label";
      fileLabel.appendChild(document.createTextNode("Файл рисунка (PNG или JPEG)"));
      var fileInput = document.createElement("input");
      fileInput.type = "file";
      fileInput.accept = "image/png,image/jpeg";
      fileInput.className = "te-image-input";
      fileInput.setAttribute("data-image-input", "");
      fileInput.setAttribute("aria-label", "Файл рисунка, блок " + (index + 1));
      if (block.file) {
        try {
          var transfer = new window.DataTransfer();
          transfer.items.add(block.file);
          fileInput.files = transfer.files;
        } catch (error) {
          // The selected file is still kept in the block state for submission.
        }
      }
      fileLabel.appendChild(fileInput);
      imageBox.appendChild(fileLabel);

      fileInput.addEventListener("change", function () {
        var selected = fileInput.files && fileInput.files[0];
        if (!selected) {
          releaseImageFile(block);
        } else {
          releasePreviewUrl(block);
          block.file = selected;
          block.replacementExpected = Boolean(block.slot);
          if (window.URL && typeof window.URL.createObjectURL === "function") {
            try {
              block.previewUrl = window.URL.createObjectURL(selected);
            } catch (error) {
              block.previewUrl = null;
            }
          }
        }
        fillImageFigure(figure, block, self.imageSources);
        self.updatePayload();
      });

      var altLabel = document.createElement("label");
      altLabel.className = "te-alt-label";
      altLabel.appendChild(document.createTextNode("Описание рисунка (необязательно)"));
      var altInput = document.createElement("textarea");
      altInput.rows = 2;
      altInput.className = "te-alt-input";
      altInput.placeholder = "Описание рисунка";
      altInput.setAttribute("aria-label", "Описание рисунка");
      bindTextareaInput(altInput, block, "alt", function () {
        var previewImage = figure.querySelector("img[data-image-preview], img[data-image-source]");
        if (previewImage) {
          previewImage.alt = block.alt;
        }
        self.updatePayload();
      });
      altLabel.appendChild(altInput);
      imageBox.appendChild(altLabel);
      main.appendChild(imageBox);
    }

    wrapper.appendChild(main);
    wrapper.appendChild(this.createBar(block.id, index));
    return wrapper;
  };

  BlockEditor.prototype.renderExpanded = function () {
    var fragment = document.createDocumentFragment();
    for (var i = 0; i < this.blocks.length; i += 1) {
      fragment.appendChild(this.createExpandedBlock(this.blocks[i], i));
    }
    this.blist.replaceChildren(fragment);
    for (var blockId in this.textareas) {
      autoGrow(this.textareas[blockId]);
    }
  };

  BlockEditor.prototype.applyPendingFocus = function () {
    var pending = this.pendingFocus;
    this.pendingFocus = null;
    if (!pending) {
      return;
    }

    if (pending.type === "text") {
      var textarea = this.textareas[pending.id];
      if (!textarea) {
        return;
      }
      textarea.focus();
      var start = Math.max(0, Math.min(pending.start, textarea.value.length));
      var end = Math.max(start, Math.min(pending.end, textarea.value.length));
      textarea.setSelectionRange(start, end);
      return;
    }

    if (pending.type === "formula") {
      var formula = this.blist.querySelector(
        '[data-edit-formula="' + pending.id + '"]'
      );
      if (formula) {
        formula.focus();
      }
      return;
    }

    if (pending.type === "block-control") {
      var scope = this.blist.querySelector(
        '[data-block-id="' + pending.blockId + '"]'
      );
      if (!scope) {
        return;
      }
      var button = scope.querySelector('[data-op="' + pending.op + '"]');
      if (button && !button.disabled) {
        button.focus();
        return;
      }
      var otherOp = pending.op === "up" ? "down" : "up";
      var other = scope.querySelector('[data-op="' + otherOp + '"]');
      if (other && !other.disabled) {
        other.focus();
        return;
      }
      this.focusBlockMain(scope, pending.blockId);
      return;
    }

    if (pending.type === "block-main") {
      var block = this.blist.querySelector(
        '[data-block-id="' + pending.blockId + '"]'
      );
      if (block) {
        this.focusBlockMain(block, pending.blockId);
      }
      return;
    }

    if (pending.type === "toolbar") {
      var control = this.root.querySelector('[data-action="' + pending.action + '"]');
      if (control) {
        control.focus();
      }
    }
  };

  BlockEditor.prototype.focusBlockMain = function (scope, blockId) {
    var textarea = this.textareas[blockId];
    if (textarea) {
      textarea.focus();
      var position = textarea.value.length;
      textarea.setSelectionRange(position, position);
      return;
    }
    var formula = scope.querySelector("[data-edit-formula]");
    if (formula) {
      formula.focus();
      return;
    }
    var fileInput = scope.querySelector("[data-image-input]");
    if (fileInput) {
      fileInput.focus();
      return;
    }
    var altInput = scope.querySelector(".te-alt-input");
    if (altInput) {
      altInput.focus();
    }
  };

  BlockEditor.prototype.toggleMode = function () {
    this.mode = this.mode === "expanded" ? "collapsed" : "expanded";
    this.render();
  };

  BlockEditor.prototype.addText = function () {
    var last = this.blocks[this.blocks.length - 1];
    var block;
    if (last && last.type === "text" && last.value === "") {
      block = last;
    } else {
      block = { id: this.newId(), type: "text", value: "" };
      this.blocks.push(block);
    }
    this.mode = "expanded";
    this.pendingFocus = {
      type: "text",
      id: block.id,
      start: block.value.length,
      end: block.value.length
    };
    this.render();
  };

  BlockEditor.prototype.addFormula = function (opener) {
    this.openInsertDialog(this.currentTextTarget(opener), opener);
  };

  BlockEditor.prototype.addImage = function () {
    var last = this.blocks[this.blocks.length - 1];
    if (last && last.type === "text" && last.value === "") {
      this.blocks.pop();
    }
    var block = {
      id: this.newId(),
      type: "image",
      slot: "",
      alt: "",
      file: null,
      previewUrl: null
    };
    this.blocks.push(block);
    this.mode = "expanded";
    this.pendingFocus = { type: "block-main", blockId: block.id };
    this.render();
  };

  BlockEditor.prototype.expandAndFocusText = function (blockId) {
    var block = this.getBlock(blockId);
    if (!block) {
      return;
    }
    var position = block.value.replace(/\r\n?/g, "\n").length;
    this.mode = "expanded";
    this.pendingFocus = {
      type: "text",
      id: blockId,
      start: position,
      end: position
    };
    this.render();
  };

  BlockEditor.prototype.move = function (index, delta) {
    var destination = index + delta;
    if (destination < 0 || destination >= this.blocks.length) {
      return;
    }
    var moved = this.blocks[index];
    this.blocks[index] = this.blocks[destination];
    this.blocks[destination] = moved;
    this.pendingFocus = {
      type: "block-control",
      blockId: moved.id,
      op: delta < 0 ? "up" : "down"
    };
    this.render();
  };

  BlockEditor.prototype.remove = function (index) {
    if (index < 0 || index >= this.blocks.length) {
      return;
    }
    var removed = this.blocks[index];
    if (removed && removed.type === "image") {
      releaseImageFile(removed);
    }
    this.blocks.splice(index, 1);
    var next = this.blocks[Math.min(index, this.blocks.length - 1)];
    this.pendingFocus = next
      ? { type: "block-main", blockId: next.id }
      : { type: "toolbar", action: "add-text" };
    this.render();
  };

  BlockEditor.prototype.dispose = function () {
    for (var i = 0; i < this.blocks.length; i += 1) {
      if (this.blocks[i].type === "image") {
        releaseImageFile(this.blocks[i]);
      }
    }
  };

  BlockEditor.prototype.showFieldError = function (error) {
    this.preview.replaceChildren();
    this.setConfirmEnabled(false);
    this.fieldError.textContent = error.message;
    this.fieldError.hidden = false;
    this.builder.markInvalid(error, this.fieldError.id);
  };

  BlockEditor.prototype.clearFieldError = function () {
    this.fieldError.hidden = true;
    this.fieldError.textContent = "";
    this.builder.markInvalid(null);
  };

  BlockEditor.prototype.setConfirmEnabled = function (enabled) {
    this.confirm.disabled = !enabled;
  };

  BlockEditor.prototype.resetPreview = function () {
    this.preview.replaceChildren(createPreviewEmpty());
  };

  BlockEditor.prototype.updatePreview = function () {
    var latex = this.builder.value;
    var display = this.radioDisplay.checked;
    this.notifyEdit();

    if (latex.trim() === "") {
      this.clearFieldError();
      this.resetPreview();
      this.setConfirmEnabled(false);
      return;
    }
    if (!isBlockString(latex) || latex.includes("\0")) {
      this.showFieldError({ message: "Запись содержит недопустимые символы." });
      return;
    }
    var issue = this.builder.error;
    if (issue) {
      this.showFieldError(issue);
      return;
    }

    var holder = document.createElement("span");
    try {
      if (
        !window.ZadachnikDisplay ||
        typeof window.ZadachnikDisplay.renderFormula !== "function"
      ) {
        throw new Error("средство отображения формул не загружено");
      }
      window.ZadachnikDisplay.renderFormula(latex, holder, display);
    } catch (error) {
      this.showFieldError({ message: "Не удалось показать формулу. Проверьте запись LaTeX: " + error.message });
      return;
    }

    this.clearFieldError();
    holder.className =
      "task-math task-math--" + (display ? "display" : "inline");
    holder.setAttribute("data-math-state", "ok");
    holder.setAttribute("data-display", display ? "true" : "false");
    holder.setAttribute("data-latex", latex);
    this.preview.replaceChildren(holder);
    if (
      window.ZadachnikDisplay &&
      typeof window.ZadachnikDisplay.refit === "function"
    ) {
      window.ZadachnikDisplay.refit();
    }
    this.setConfirmEnabled(true);
  };

  BlockEditor.prototype.openDialog = function () {
    if (typeof this.dialog.showModal === "function") {
      this.dialog.showModal();
    } else {
      this.dialog.setAttribute("open", "");
    }
    this.builder.focus();
    if (
      window.ZadachnikDisplay &&
      typeof window.ZadachnikDisplay.refit === "function"
    ) {
      window.ZadachnikDisplay.refit();
    }
  };

  BlockEditor.prototype.openInsertDialog = function (target, opener) {
    if (this.dialog.open) {
      return;
    }
    this.dialogState = {
      mode: "insert",
      target: target,
      opener: opener
    };
    // showModal remembers the focused element itself, so give it a local one.
    (target ? target.textarea : opener).focus();

    this.dialogTitle.textContent = "Новая формула";
    this.confirm.textContent = "Вставить формулу";
    if (target) {
      this.radioInline.checked = true;
    } else {
      this.radioDisplay.checked = true;
    }
    this.builder.open("");
    this.openDialog();
  };

  BlockEditor.prototype.openEditDialog = function (blockId, opener) {
    if (this.dialog.open) {
      return;
    }
    var block = this.getBlock(blockId);
    if (!block || block.type !== "latex") {
      return;
    }

    this.dialogState = {
      mode: "edit",
      blockId: blockId,
      opener: opener
    };
    opener.focus();
    this.dialogTitle.textContent = "Изменить формулу";
    this.confirm.textContent = "Применить";
    if (block.display) {
      this.radioDisplay.checked = true;
    } else {
      this.radioInline.checked = true;
    }
    this.builder.open(block.value);
    this.openDialog();
  };

  BlockEditor.prototype.cancelFormula = function () {
    var state = this.dialogState;
    this.dialogState = null;
    if (this.dialog.open) {
      this.dialog.close();
    } else {
      this.dialog.removeAttribute("open");
    }
    this.builder.close();
    this.clearFieldError();
    this.resetPreview();
    this.setConfirmEnabled(false);
    this.notifyEdit();

    if (state && this.ownsTextTarget(state.target)) {
      var target = state.target;
      target.textarea.focus();
      target.textarea.setSelectionRange(target.start, target.end, target.direction);
    } else if (state && this.root.contains(state.opener)) {
      state.opener.focus();
    }
  };

  BlockEditor.prototype.confirmFormula = function () {
    var state = this.dialogState;
    if (!state || this.confirm.disabled) {
      return;
    }
    var latex = this.builder.value;
    if (latex.trim() === "") {
      this.updatePreview();
      return;
    }
    var display = this.radioDisplay.checked;

    if (state.mode === "edit") {
      var block = this.getBlock(state.blockId);
      if (!block || block.type !== "latex") {
        this.cancelFormula();
        return;
      }
      block.value = latex;
      block.display = display;
      this.dialogState = null;
      if (this.dialog.open) {
        this.dialog.close();
      }
      this.builder.close();
      this.pendingFocus = { type: "formula", id: block.id };
      this.render();
      return;
    }

    var target = state.target;
    if (target && !this.ownsTextTarget(target)) {
      this.cancelFormula();
      return;
    }
    this.dialogState = null;
    if (this.dialog.open) {
      this.dialog.close();
    }
    this.builder.close();
    this.insertFormula(target, latex, display);
  };

  BlockEditor.prototype.insertFormula = function (target, latex, display) {
    var formula = {
      id: this.newId(),
      type: "latex",
      value: latex,
      display: display
    };
    var rightBlock = null;
    var index = target ? this.indexOfBlock(target.block.id) : -1;

    if (index !== -1) {
      var source = target.value;
      var left = source.slice(0, sourceOffset(source, target.start));
      var right = source.slice(sourceOffset(source, target.end));
      var replacement = [];
      if (left !== "") {
        replacement.push({ id: this.newId(), type: "text", value: left });
      }
      rightBlock = { id: this.newId(), type: "text", value: right };
      replacement.push(formula, rightBlock);
      this.blocks.splice(index, 1, ...replacement);
    }

    if (!rightBlock) {
      var last = this.blocks[this.blocks.length - 1];
      if (last && last.type === "text" && last.value === "") {
        rightBlock = last;
        this.blocks.splice(this.blocks.length - 1, 0, formula);
      } else {
        rightBlock = { id: this.newId(), type: "text", value: "" };
        this.blocks.push(formula);
        this.blocks.push(rightBlock);
      }
    }

    this.mode = "expanded";
    this.pendingFocus = {
      type: "text",
      id: rightBlock.id,
      start: 0,
      end: 0
    };
    this.render();
  };

  function autoGrowAll() {
    var textareas = document.querySelectorAll(".task-editor .te-textarea");
    for (var i = 0; i < textareas.length; i += 1) {
      autoGrow(textareas[i]);
    }
  }

  function mount(root) {
    if (!root.__taskEditor) {
      root.__taskEditor = new BlockEditor(root);
    }
  }

  function collectFiles(root) {
    return root && root.__taskEditor ? root.__taskEditor.collectFiles() : [];
  }

  function collectReplacementSlots(root) {
    return root && root.__taskEditor ? root.__taskEditor.collectReplacementSlots() : [];
  }

  function editState(root) {
    var editor = root.__taskEditor;
    if (!editor) return [];
    var draft = editor.dialogState;
    var original = draft && draft.mode === "edit" ? editor.getBlock(draft.blockId) : null;
    var formulaChanged = draft && (
      editor.builder.value !== (original ? original.value : "") ||
      (original && editor.radioDisplay.checked !== original.display)
    );
    return [
      editor.payload.value, editor.blocks.length, Boolean(formulaChanged),
      ...editor.collectFiles().flatMap(function (upload) { return [upload.index, upload.file]; }),
      ...editor.collectReplacementSlots()
    ];
  }

  function dispose(root) {
    if (root && root.__taskEditor && typeof root.__taskEditor.dispose === "function") {
      root.__taskEditor.dispose();
    }
  }

  function init() {
    document.querySelectorAll("[data-task-editor]").forEach(mount);
  }

  window.ZadachnikBlockEditor = {
    mount: mount,
    previewBlocks: function (root) { return root.__taskEditor.serialize(true); },
    collectFiles: collectFiles,
    collectReplacementSlots: collectReplacementSlots,
    editState: editState,
    dispose: dispose
  };

  window.addEventListener("resize", autoGrowAll);
  if (document.fonts && document.fonts.ready && typeof document.fonts.ready.then === "function") {
    document.fonts.ready.then(autoGrowAll);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
