r"""PowerShell, from the project root (then open /tests.html):

$stand = .\.venv\Scripts\python.exe -m bank.tests.browser_stand
.\.venv\Scripts\python.exe -m http.server 8764 --bind 127.0.0.1 --directory $stand
"""

import os
import shutil
import tempfile
from pathlib import Path

import django
from django.template import Context, Template


PAGE = r"""{% load bank_editor %}<!doctype html>
<html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Задачник · Формулы 6.3.4.3</title>
{% include "bank/editor/assets.html" %}
<style>
body { margin: auto; max-width: 860px; padding: 12px; background: #f4f6fb;
       color: #172a44; font: 15px/1.5 "Segoe UI", sans-serif; }
h1 { font-size: 22px; } h2 { font-size: 17px; }
main > button { padding: 8px; margin: 10px 0; cursor: pointer; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
<main>
<h1>Задачник. Формулы</h1>
<p>Щёлкните по тексту, поставьте курсор между двумя пробелами и нажмите Alt+=.</p>
<form id="pair">
{% block_editor first field="first" %}
<h2>Второе условие</h2>
{% block_editor other field="other" %}
</form>
<button type="button" id="reopen">Пересоздать первый редактор из v1</button>
<details><summary>Данные v1 первого условия</summary><pre id="payload"></pre></details>
<h2>Короткий корень и длинная формула</h2>
{% block_editor sizes field="sizes" %}
<p><a href="tests.html">Браузерные проверки</a> · <a href="display.html">Вывод без редактора</a></p>
</main>
<template id="empty">{% block_editor empty field="first" %}</template>
<script>
const first = () => document.querySelector('[data-field="first"]');
const payload = root => root.querySelector("[data-payload]");
const editor = () => document.querySelector('[data-field="other"]').__taskEditor.constructor;
function reopen(raw = payload(first()).value) {
  const root = document.querySelector("#empty").content.firstElementChild.cloneNode(true);
  payload(root).value = raw;
  first().replaceWith(root);
  const Editor = editor();
  root.__taskEditor = new Editor(root);
  return root;
}
document.querySelector("#pair").onsubmit = event => event.preventDefault();
document.querySelector("#reopen").onclick = () => reopen();
function report() {
  document.querySelector("#payload").textContent = payload(first()).value;
}
document.addEventListener("click", report);
document.addEventListener("input", report);
report();
</script></html>"""

DISPLAY_PAGE = """{% load bank_display %}<!doctype html>
<html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Задачник · Вывод без редактора</title>
{% include "bank/display/assets.html" %}
<main>{% render_blocks blocks %}</main>
</html>"""


def build():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    os.environ.setdefault("DJANGO_SECRET_KEY", "static-template-fixture")
    os.environ.setdefault("DB_PASSWORD", "unused")
    django.setup()
    from django.conf import settings

    parent = Path(tempfile.gettempdir()) / "opencode"
    parent.mkdir(exist_ok=True)
    target = Path(tempfile.mkdtemp(prefix="zadachnik-formula-", dir=parent))
    for folder in ("bank", "vendor/katex"):
        shutil.copytree(settings.BASE_DIR / "static" / folder, target / "static" / folder)
    for name in ("tests.html", "formula-tests.js"):
        shutil.copy2(Path(__file__).with_name("browser") / name, target / name)
    page = Template(PAGE).render(Context({
        "first": [{"type": "text", "value": "Вычислите  при положительном y."}],
        "other": [
            {"type": "text", "value": "Найдите значение выражения при "},
            {"type": "latex", "value": "x=2", "display": False},
            {"type": "text", "value": "."},
            {"type": "latex", "value": r"\frac{\sqrt{{x}^{2}+5}}{2x-3}", "display": True},
        ],
        "sizes": [
            {"type": "latex", "value": r"\sqrt{49}", "display": False},
            {"type": "text", "value": " и "},
            {"type": "latex", "value": r"x=" + r"\frac{\sqrt{a+b}}{y^2}+" * 15 + "1",
             "display": False},
        ],
        "empty": [],
    }))
    (target / "index.html").write_text(page, encoding="utf-8")
    (target / "display.html").write_text(Template(DISPLAY_PAGE).render(Context({
        "blocks": [
            {"type": "latex", "value": r"\sqrt{49}", "display": False},
            {"type": "latex", "value": r"\sqrt{" * 17 + "x" + "}" * 17, "display": True},
            {"type": "latex", "value": r"{\left(-2\right)}^{2}", "display": True},
        ],
    })), encoding="utf-8")
    print(target)


if __name__ == "__main__":
    build()
