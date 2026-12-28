r"""PowerShell, from the project root (then open /task-editor):

.\.venv\Scripts\python.exe -m bank.tests.browser_stand --serve --port 8766

The static formula/display fixtures can also be generated without the server:
$stand = .\.venv\Scripts\python.exe -m bank.tests.browser_stand
.\.venv\Scripts\python.exe -m http.server 8764 --bind 127.0.0.1 --directory $stand
"""

import argparse
import json
import os
import shutil
import struct
import tempfile
import zlib
from functools import partial
from http.server import HTTPServer, SimpleHTTPRequestHandler
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit
from uuid import uuid4

import django
from django import forms
from django.core.files.uploadhandler import MemoryFileUploadHandler
from django.http import QueryDict
from django.http.multipartparser import MultiPartParser, MultiPartParserError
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
    for name in ("tests.html", "formula-tests.js", "task-form-tests.html", "task-form-tests.js"):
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
    return target


def make_seed_png(first=(222, 74, 60, 255), second=(56, 104, 208, 255)):
    """Distinguishable checkerboard PNG generated with the standard library."""
    size = 96
    rows = []
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            row.extend(first if (x // 24 + y // 24) % 2 == 0 else second)
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag, payload):
        return (
            struct.pack(">I", len(payload))
            + tag
            + payload
            + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


SEED_PNG = make_seed_png()
SEED_PNG_ALT = make_seed_png((68, 162, 92, 255), (235, 196, 62, 255))
MAX_STAND_BODY = 32 * 1024 * 1024


class StandMemoryFileUploadHandler(MemoryFileUploadHandler):
    def handle_raw_input(self, input_data, META, content_length, boundary, encoding=None):
        self.activated = True


def stand_link(slot, asset):
    return SimpleNamespace(slot=slot, asset=asset)


def stand_store_asset(assets, *, data, media_type="image/png", filename=""):
    pk = max(assets, default=0) + 1
    asset = SimpleNamespace(
        pk=pk,
        storage_key=f"stand/assets/{pk:032x}.png",
        media_type=media_type,
        data=data,
        filename=filename,
    )
    assets[pk] = asset
    return asset


def stand_image_slots(content):
    slots = []

    def add_block(block):
        if isinstance(block, dict) and block.get("type") == "image":
            slot = block.get("slot")
            if isinstance(slot, str) and slot not in slots:
                slots.append(slot)

    for section in ("statement", "hint", "solution", "criteria"):
        for block in content.get(section, []) or []:
            add_block(block)
    for group in ("options", "elements"):
        for row in content.get(group, []) or []:
            for block in row.get("blocks", []) or []:
                add_block(block)
    return slots


def stand_seed_links(assets, content):
    return [
        stand_link(
            slot,
            stand_store_asset(
                assets,
                data=SEED_PNG if index % 2 == 0 else SEED_PNG_ALT,
                filename=f"seed_{slot}.png",
            ),
        )
        for index, slot in enumerate(stand_image_slots(content))
    ]


def stand_editor(task=None, data=None, files=None, expected_replacements=()):
    from accounts.models import User
    from bank.editor import TaskEditor

    actor = User(pk=1, role=User.Role.TEACHER)
    editor = TaskEditor(
        data, files=files, task=task, actor=actor,
        expected_replacements=expected_replacements,
    )
    # The stand has one fixture topic. The Django tests exercise the real topic lookup.
    editor.metadata.fields["topic"] = forms.ChoiceField(
        label="Тема", choices=(("1", "Математика"),),
    )
    if task is None and data is None:
        editor.metadata.initial.update(topic="1", grade=9, difficulty=2, source="Собственное задание")
    return editor


def stand_card(kind, content, key, *, max_points=1, asset_links=(), **metadata):
    defaults = {"grade": 9, "difficulty": 2, "source": "Демонстрационное задание"}
    links = tuple(asset_links)
    return SimpleNamespace(
        **(defaults | metadata), topic_id="1", owner_id=1,
        kind=kind, content=content, key=key, max_points=max_points,
        asset_links=SimpleNamespace(select_related=lambda *args: links),
    )


def examples(assets=None):
    from .card_examples import EXTENDED_CARD, MATCHING_CARD, NUMBER_CARD, PROOF_CARD, card_copy

    if assets is None:
        assets = {}
    choice = {
        "kind": "choice",
        "key": "opt_b",
        "content": {
            "version": 1,
            "statement": [
                {"type": "text", "value": "Выберите выражение, равное "},
                {"type": "latex", "value": r"\sqrt{16}", "display": False},
                {"type": "text", "value": "."},
            ],
            "options": [
                {"id": ref, "blocks": [{"type": "latex", "value": formula, "display": False}]}
                for ref, formula in (("opt_a", r"2^3"), ("opt_b", r"2^2"), ("opt_c", r"4^2"))
            ],
        },
    }
    proof = card_copy(PROOF_CARD)
    proof_links = stand_seed_links(assets, proof["content"])
    return {
        "number": ("Число: разность дробей", stand_card(**NUMBER_CARD)),
        "choice": ("Выбор: выражения со степенями", stand_card(**choice)),
        "matching": ("Соответствие: квадратные корни", stand_card(**MATCHING_CARD)),
        "extended": ("Два подпункта: квадратное уравнение", stand_card(**EXTENDED_CARD, max_points=2)),
        "proof": (
            "Доказательство: медиана треугольника",
            stand_card(**proof, max_points=2, asset_links=proof_links),
        ),
    }


class TaskStandHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, directory, demos, saved, assets):
        self.demos = demos
        self.saved = saved
        self.assets = assets
        super().__init__(*args, directory=directory)

    def task_slug(self):
        return parse_qs(urlsplit(self.path).query).get("card", ["new"])[0]

    def image_sources(self, slug, task):
        """Authorized slot-to-source map for saved links of this card only."""
        if task is None:
            return {}
        return {
            link.slot: "/task-editor/asset/" + quote(slug, safe="") + "/" + quote(link.slot, safe="")
            for link in task.asset_links.select_related("asset")
        }

    def show_editor(self, slug, editor, *, errors="", status=200, task=None):
        page = Template(Path(__file__).with_name("browser").joinpath("task-editor.html").read_text(
            encoding="utf-8"
        )).render(Context({
            "editor": editor, "examples": [(key, title) for key, (title, _) in self.demos.items()],
            "reopened": slug in self.saved and not editor.is_bound,
            "transport_error": errors,
            "image_sources": self.image_sources(slug, task),
        })).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(page)

    def serve_asset(self, tail):
        from accounts.access import AccessDenied

        parts = tail.split("/")
        if len(parts) != 2 or not all(parts):
            return self.send_error(404)
        slug, slot = (unquote(part) for part in parts)
        task = self.saved.get(slug) or self.demos.get(slug, (None, None))[1]
        if task is None:
            return self.send_error(404)
        try:
            stand_editor(task)
        except AccessDenied:
            return self.send_error(404)
        link = next(
            (item for item in task.asset_links.select_related("asset") if item.slot == slot),
            None,
        )
        if link is None:
            return self.send_error(404)
        data = link.asset.data
        self.send_response(200)
        self.send_header("Content-Type", link.asset.media_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path.startswith("/task-editor/asset/"):
            return self.serve_asset(path.removeprefix("/task-editor/asset/"))
        if path != "/task-editor":
            return super().do_GET()
        slug = self.task_slug()
        task = self.saved.get(slug) or self.demos.get(slug, (None, None))[1]
        if task is None and slug != "new":
            return self.send_error(404)
        self.show_editor(slug, stand_editor(task), task=task)

    def read_form(self):
        from bank.editor_form import decode_task_files

        content_type = self.headers.get_content_type()
        if content_type not in ("application/x-www-form-urlencoded", "multipart/form-data"):
            self.send_error(415)
            return None
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(400)
            return None
        if not 0 < size <= MAX_STAND_BODY:
            self.send_error(400)
            return None
        body = self.rfile.read(size)
        if content_type == "application/x-www-form-urlencoded":
            return QueryDict(body, encoding="utf-8"), {}
        meta = {
            "CONTENT_TYPE": self.headers.get("Content-Type", ""),
            "CONTENT_LENGTH": str(size),
        }
        try:
            post, files = MultiPartParser(
                meta, BytesIO(body), [StandMemoryFileUploadHandler()], encoding="utf-8"
            ).parse()
            return post, decode_task_files(files)
        except (MultiPartParserError, ValueError) as exc:
            self.send_error(400, explain=400, message=str(exc))
            return None

    def do_POST(self):
        from bank.editor_form import decode_replacement_slots, decode_task_form

        if urlsplit(self.path).path != "/task-editor":
            return self.send_error(404)
        if self.headers.get("Origin") != f"http://127.0.0.1:{self.server.server_port}":
            return self.send_error(403)
        form = self.read_form()
        if form is None:
            return
        post, files = form

        slug = self.task_slug()
        task = self.saved.get(slug) or self.demos.get(slug, (None, None))[1]
        if task is None and slug != "new":
            return self.send_error(404)
        try:
            data = decode_task_form(post)
            replacements = decode_replacement_slots(post)
        except ValueError as exc:
            self.show_editor(slug, stand_editor(task), errors=str(exc), status=422, task=task)
            return
        editor = stand_editor(task, data, files, expected_replacements=replacements)
        payload = editor.payload
        if payload is None:
            self.show_editor(slug, editor, status=422, task=task)
            return

        links = [stand_link(slot, asset) for slot, asset in payload["assets"].items()]
        for slot, upload in payload["images"].items():
            upload.seek(0)
            media_type = getattr(upload, "content_type", "image/png")
            if media_type not in ("image/png", "image/jpeg"):
                media_type = "image/png"
            asset = stand_store_asset(
                self.assets,
                data=upload.read(),
                media_type=media_type,
                filename=getattr(upload, "name", ""),
            )
            links.append(stand_link(slot, asset))
        if slug not in self.saved:
            slug = uuid4().hex
        self.saved[slug] = stand_card(**{
            field: payload[field]
            for field in ("kind", "content", "key", "max_points", "grade", "difficulty", "source")
        }, asset_links=links)
        location = "/task-editor?" + urlencode({"card": slug})
        if self.headers.get("Accept") == "application/json":
            body = json.dumps({"saved": True, "location": location}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(303)
        self.send_header("Location", location)
        self.end_headers()


def main():
    parser = argparse.ArgumentParser(description="Локальный браузерный стенд редактора")
    parser.add_argument("--serve", action="store_true", help="открыть стенд с проверкой карточек")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    target = build()
    if not args.serve:
        print(target)
        return
    assets = {}
    handler = partial(
        TaskStandHandler,
        directory=target,
        demos=examples(assets),
        saved={},
        assets=assets,
    )
    try:
        with HTTPServer(("127.0.0.1", args.port), handler) as server:
            print(f"http://127.0.0.1:{args.port}/task-editor", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        shutil.rmtree(target)


if __name__ == "__main__":
    main()
