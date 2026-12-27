(function () {
  "use strict";

  // A field alternates editable strings and templates. Empty strings on either
  // side of a template are insertion points, not additional required fields.
  const templates = {
    frac: ["Дробь", "□", "Числитель", "Знаменатель"],
    pow: ["Степень", "xⁿ", "Основание", "Показатель"],
    sub: ["Индекс", "xₙ", "Основание", "Индекс"],
    sqrt: ["Корень", "√□", "Под корнем"],
    root: ["Корень степени n", "ⁿ√□", "Степень корня", "Под корнем"],
    log: ["Логарифм", "logₐ", "Основание логарифма", "Аргумент"],
    round: ["Скобки", "(□)", "Выражение"],
    square: ["Квадратные скобки", "[□]", "Выражение"],
    abs: ["Модуль", "|□|", "Под модулем"],
    system: ["Система уравнений", "{ …", "Уравнение 1", "Уравнение 2"]
  };
  const basics = Object.keys(templates);
  const brackets = { round: "()", square: "[]", abs: "||" };
  const intervals = ["()", "[]", "(]", "[)"];
  for (const pair of intervals) {
    const icon = pair[0] + "□;□" + pair[1];
    templates[pair] = ["Интервал " + icon, icon, "Левая граница", "Правая граница"];
    brackets[pair] = pair;
  }
  const functions = {
    sin: "\\sin", cos: "\\cos", tg: "\\operatorname{tg}", ctg: "\\operatorname{ctg}", ln: "\\ln"
  };
  for (const key of Object.keys(functions)) {
    templates[key] = [key, key, "Аргумент"];
  }
  const tabs = {
    "Основные": basics,
    "Функции": [...Object.keys(functions), "log", "π", "∞"],
    "Знаки": [..."+−±·×÷=≠≤≥<>∈∉∩∪∅⊂⊆∖ℝ∞", ...intervals],
    "Геометрия": [..."∠△⊥∥°π≅∼"],
    "Буквы": [..."αβγδΔφθωπ"]
  };
  const symbols = {
    "α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "Δ": "Delta",
    "φ": "varphi", "ϕ": "phi", "θ": "theta", "ω": "omega", "π": "pi", "∞": "infty",
    "≤": "le", "≥": "ge", "≠": "ne", "±": "pm", "×": "times", "·": "cdot", "÷": "div",
    "∠": "angle", "△": "triangle", "⊥": "perp", "∥": "parallel", "°": "degree",
    "≅": "cong", "∼": "sim", "∈": "in", "∉": "notin", "∩": "cap", "∪": "cup",
    "∅": "emptyset", "⊂": "subset", "⊆": "subseteq", "∖": "setminus", "ℝ": "mathbb{R}"
  };
  const glyphs = new Map(Object.entries(symbols).map(([glyph, command]) => ["\\" + command, glyph]));
  glyphs.set("\\leq", "≤").set("\\geq", "≥").set("\\neq", "≠");
  const names = new Map(Object.entries(functions).map(([name, command]) => [command, name]));
  names.set("\\tg", "tg").set("\\ctg", "ctg");
  const special = /[\\{}_^%&#$~\r\n\u0000]/;
  const emptyMessage = "Заполните пустые поля формулы.";
  const tokenPattern = /\\(?:begin\{cases\}|end\{cases\}|mathbb\{R\}|operatorname\{c?tg\}|[a-zA-Z@]+|[\s\S])|;\\,|\S/gu;

  function node(kind, ...fields) {
    return { kind, fields: fields.length ? fields : templates[kind].slice(2).map(() => [""]) };
  }

  function issue(field) {
    if (field.length === 1 && !field[0].trim()) return { message: emptyMessage, field, index: 0 };
    for (const [index, part] of field.entries()) {
      if (typeof part === "string") {
        if (special.test(part)) {
          return { message: "Используйте шаблоны сверху или перейдите в режим LaTeX.", field, index };
        }
      } else {
        for (const child of part.fields) {
          const error = issue(child);
          if (error) return error;
        }
      }
    }
    return null;
  }

  function powerParens(field) {
    const [leaf, part, tail] = field;
    if (field.length > 1) {
      // Fractions, radicals, fences and indexed atoms already show their scope.
      // A function or another power needs its own fence to distinguish (sin x)^n
      // from sin^n x, and (x^m)^n from a tower of exponents.
      return !!(leaf.trim() || tail.trim() || field.length > 3 ||
        (!brackets[part.kind] && !["frac", "sqrt", "root", "sub"].includes(part.kind)));
    }
    const base = leaf.trim();
    if (!base || /^(?:[\p{L}∞]|\d+(?:[.,]\d+)?)$/u.test(base)) return false;
    if (base.startsWith("|") && base.endsWith("|") &&
        base.length > 2 && !base.slice(1, -1).includes("|")) return false;
    if (base[0] !== "(" && base[0] !== "[") return true;
    const stack = [];
    for (let i = 0; i < base.length; i++) {
      const char = base[i];
      if (char === "(" || char === "[") stack.push(char === "(" ? ")" : "]");
      if (char === ")" || char === "]") {
        if (stack.pop() !== char || (!stack.length && i < base.length - 1)) return true;
      }
    }
    return stack.length !== 0;
  }

  // Inspect explicit required arguments without asking the visual decoder to
  // understand their contents. An opaque numerator may still have an empty
  // denominator. Empty TeX groups outside these template positions are legal.
  function missingArgument(source, checkBase) {
    const tokens = source.match(/\\verb\*([\s\S]).*?\1|\\verb([^*a-zA-Z]).*?\2|\\(?:begin\{cases\}|end\{cases\}|[a-zA-Z@]+|[\s\S])|;\\,|%[^\n]*|\S/gu)
      ?.filter(token => !token.startsWith("%")) || [];
    const ends = new Map(), blanks = new Set(), braces = [], fences = [], environments = [];
    for (const [i, token] of tokens.entries()) {
      if (token === "{") braces.push({ start: i, blank: true });
      else if (token === "}" && braces.length) {
        const { start, blank } = braces.pop();
        ends.set(start, i);
        if (blank) blanks.add(start);
        else if (braces.length) braces.at(-1).blank = false;
      } else if (braces.length) braces.at(-1).blank = false;
    }
    const empty = i => blanks.has(i);
    const next = i => (ends.get(i) ?? i) + 1;
    let groupDepth = 0;
    for (const [i, token] of tokens.entries()) {
      const arg = i + 1;
      if (token === "{") groupDepth++;
      if (token === "}") groupDepth--;
      if (["\\frac", "\\dfrac", "\\tfrac"].includes(token) && (empty(arg) || empty(next(arg)))) {
        return emptyMessage;
      }
      if (token === "\\sqrt") {
        if (empty(arg)) return emptyMessage;
        if (tokens[arg] === "[") {
          let j = arg + 1;
          if (tokens[j] === "]" || (empty(j) && tokens[next(j)] === "]")) return emptyMessage;
          // A bracket inside a group cannot close the optional argument.
          for (; j < tokens.length && tokens[j] !== "]"; j = next(j)) {}
          if (empty(j + 1)) return emptyMessage;
        }
      }
      if ((token === "^" || token === "_") && (empty(arg) || (checkBase && empty(i - 2)))) {
        return emptyMessage;
      }
      if (token === "\\left") fences.push(i + 2);
      if (token === "\\right" && fences.length) {
        const start = fences.pop();
        if (["(", "[", "|"].includes(tokens[start - 1]) &&
            (start === i || tokens[start] === ";\\," || tokens[i - 1] === ";\\,")) return emptyMessage;
      }
      if (token === "\\begin{cases}" || token === "\\begin") {
        environments.push(token === "\\begin{cases}" ? groupDepth : null);
      }
      if (token === "\\end{cases}" || token === "\\end") environments.pop();
      if ((token === "\\begin{cases}" || token === "\\\\") && environments.at(-1) === groupDepth &&
          (empty(arg) || tokens[arg] === "\\\\" || (token === "\\begin{cases}" && tokens[arg] === "\\end{cases}"))) {
        return emptyMessage;
      }
    }
    return "";
  }

  function encode(field) {
    return field.map(part => {
      if (typeof part === "string") {
        return part.replace(/./gu, c => symbols[c] ? "\\" + symbols[c] + " " : c === "−" ? "-" : c);
      }
      const { kind, fields } = part;
      const args = fields.map(encode);
      const [a, b] = args;
      switch (kind) {
        case "frac": return `\\frac{${a}}{${b}}`;
        case "pow": return `{${powerParens(fields[0]) ? `\\left(${a}\\right)` : a}}^{${b}}`;
        case "sub": return `{${a}}_{${b}}`;
        case "sqrt": return `\\sqrt{${a}}`;
        // Group the degree so a nested closing bracket cannot end it early.
        case "root": return `\\sqrt[{${a}}]{${b}}`;
        case "log": return `\\log_{${a}}\\left(${b}\\right)`;
        case "system": return "\\begin{cases}{" + args.join("}\\\\{") + "}\\end{cases}";
      }
      if (functions[kind]) return `${functions[kind]}\\left(${a}\\right)`;
      const [left, right] = brackets[kind];
      return `\\left${left}${args.join(";\\,")}\\right${right}`;
    }).join("");
  }

  // Read only the notation emitted above and simple atom/script equivalents.
  // Commands are whole tokens: never match a known prefix of an unknown command.
  // Unrecognised grouping, suffixes or commands leave the entire source manual.
  function decode(source) {
    if (window.ZadachnikDisplay.complexityError(source)) return null;
    const tokens = source.match(tokenPattern) || [];
    let pos = 0;
    let depth = 0;
    const fail = () => { throw new SyntaxError(); };
    function take(token) {
      if (tokens[pos] !== token) return false;
      pos++;
      return true;
    }
    function expect(token) {
      if (!take(token)) fail();
    }
    function literal() {
      const token = tokens[pos++];
      if (glyphs.has(token)) return glyphs.get(token);
      if (!token || special.test(token)) fail();
      return token;
    }
    function group() {
      expect("{");
      const result = sequence("}");
      expect("}");
      return result;
    }
    function argument() {
      return tokens[pos] === "{" ? group() : [literal()];
    }
    function delimited() {
      const sized = take("\\left");
      const left = tokens[pos++];
      const endings = sized ? ["\\right"] : [")", "]"];
      const separator = sized ? ";\\," : ";";
      const first = sequence(...endings, separator);
      const second = take(separator) ? sequence(...endings) : null;
      if (sized) expect("\\right");
      const pair = left + tokens[pos++];
      if (second && intervals.includes(pair)) return node(pair, first, second);
      const kind = ["round", "square", "abs"].find(key => brackets[key] === pair);
      if (!kind || second || (!sized && first.length === 1 && !first[0])) fail();
      return node(kind, first);
    }
    function parentheses() {
      const wrapper = delimited();
      if (wrapper.kind !== "round") fail();
      return wrapper.fields[0];
    }
    function equation() {
      return tokens[pos] === "{" ? group() : sequence("\\\\", "\\end{cases}");
    }
    function atom() {
      if (take("\\frac")) return node("frac", argument(), argument());
      if (take("\\sqrt")) {
        if (!take("[")) return node("sqrt", argument());
        const degree = tokens[pos] === "{" ? group() : sequence("]");
        expect("]");
        return node("root", degree, argument());
      }
      if (take("\\log")) {
        expect("_");
        return node("log", argument(), parentheses());
      }
      if (names.has(tokens[pos])) return node(names.get(tokens[pos++]), parentheses());
      if (take("\\begin{cases}")) {
        const rows = [equation()];
        while (take("\\\\")) rows.push(equation());
        expect("\\end{cases}");
        if (rows.length < 2) fail();
        return node("system", ...rows);
      }
      const token = tokens[pos];
      // Plain vertical bars are literal. A literal empty pair (e.g. f())
      // is not a request for a template with a required expression.
      if (token === "\\left" || (token === "(" && tokens[pos + 1] !== ")") ||
          (token === "[" && tokens[pos + 1] !== "]")) return delimited();
      return literal();
    }
    function sequence(...stop) {
      if (++depth > window.ZadachnikDisplay.maxDepth + 1) fail();
      const field = [""];
      while (pos < tokens.length && !stop.includes(tokens[pos])) {
        const grouped = tokens[pos] === "{";
        let part = grouped ? group() : atom();
        if (tokens[pos] === "^" || tokens[pos] === "_") {
          const kind = tokens[pos++] === "^" ? "pow" : "sub";
          const base = grouped ? part : typeof part === "string" ? [part] : ["", part, ""];
          if ((grouped && base.length === 1 && !base[0]) ||
              (typeof part === "string" && /^[)\]|]$/.test(part))) fail();
          part = node(kind, base, argument());
        } else if (grouped) {
          fail();
        }
        if (typeof part === "string") field[field.length - 1] += part;
        else field.push(part, "");
      }
      depth--;
      return field;
    }
    try {
      return sequence();
    } catch (error) {
      if (error instanceof SyntaxError || error instanceof RangeError) return null;
      throw error;
    }
  }

  window.ZadachnikFormula = { templates, tabs, brackets, node, encode, decode, issue,
    missingArgument, powerParens };
})();
