import html
import re
from copy import deepcopy
from pathlib import Path

import bank
from django.contrib.staticfiles import finders
from django.core.exceptions import ValidationError
from django.template import Context, Template
from django.test import SimpleTestCase, TestCase

from bank.editor import TaskEditor
from bank.editor_blocks import (
    decode_block_payload,
    editor_blocks,
    encode_block_payload,
)
from bank.models import Asset, Task, Topic
from bank.tests.card_examples import PROOF_CARD
from bank.tests.helpers import TemporaryStorageMixin
from bank.tests.test_images import make_image, uploaded
from bank.tests.test_models import create_teacher
from bank.validators import validate_task_definition


RENDER_EDITOR = Template(
    '{% load bank_editor %}{% block_editor blocks field="statement" label="Условие" %}'
)


def decode_rendered_payload(rendered):
    match = re.search(
        r'<input type="hidden" name="[^"]*" value="([^"]*)" data-payload>',
        rendered,
    )
    if match is None:
        raise AssertionError("Скрытое поле с блоками не найдено.")
    return decode_block_payload(html.unescape(match.group(1)))


class EditorBlocksTests(SimpleTestCase):
    def test_editor_blocks_keeps_order_whitespace_and_strips_unknown_fields(self):
        raw = [
            None,
            {"type": "text", "value": ""},
            {
                "type": "text",
                "value": "  Первый абзац.\n\n\tВторой абзац.  ",
                "author": "secret",
            },
            {
                "type": "latex",
                "value": r"\frac{\sqrt{49}}{7}",
                "display": False,
                "key": "secret",
            },
            {
                "type": "image",
                "slot": "graph_a",
                "alt": "График <функции>",
                "storage_key": "bank/assets/secret.png",
                "url": "https://example.invalid/chart.png",
                "asset_id": 42,
            },
            {"type": "text", "value": " \n\t"},
            {"type": "latex", "value": "x=2", "display": 1},
            {"type": "image", "slot": "graph_b", "alt": 12},
            {"type": "unknown", "value": "x"},
        ]
        original = deepcopy(raw)

        self.assertEqual(
            editor_blocks(raw),
            [
                {"type": "text", "value": "  Первый абзац.\n\n\tВторой абзац.  "},
                {
                    "type": "latex",
                    "value": r"\frac{\sqrt{49}}{7}",
                    "display": False,
                },
                {
                    "type": "image",
                    "slot": "graph_a",
                    "alt": "График <функции>",
                },
                {"type": "text", "value": " \n\t"},
            ],
        )
        self.assertEqual(raw, original)
        self.assertEqual(editor_blocks(None), [])
        self.assertEqual(editor_blocks({"type": "text", "value": "x"}), [])

    def test_payload_round_trip_preserves_unicode_quotes_and_exact_whitespace(self):
        blocks = [
            {"type": "text", "value": ""},
            {
                "type": "text",
                "value": '  <script>alert("x")</script> & "кавычки"\n\n\tконец  ',
            },
            {"type": "latex", "value": r'\frac{1}{2} "x" < y', "display": True},
            {"type": "image", "slot": "graph_a", "alt": "Описание <рисунка>"},
            {"type": "text", "value": " "},
        ]
        payload = encode_block_payload(blocks)
        expected = editor_blocks(blocks)

        self.assertIn("кавычки", payload)
        self.assertNotIn("\\u043a", payload)
        self.assertEqual(decode_block_payload(payload), expected)

    def test_decode_rejects_malformed_shapes_and_unknown_fields(self):
        invalid_payloads = (
            None,
            b"[]",
            1,
            "",
            "{",
            "{}",
            '"text"',
            "[null]",
            '["text"]',
            '[{"type":"unknown","value":"x"}]',
            '[{"type":"text","value":1}]',
            '[{"type":"text","value":"x","extra":true}]',
            '[{"type":"latex","value":"x","display":1}]',
            '[{"type":"latex","value":"x"}]',
            '[{"type":"latex","value":1,"display":false}]',
            '[{"type":"image","slot":"graph_a"}]',
            '[{"type":"image","slot":1,"alt":"x"}]',
            '[{"type":"image","slot":"graph_a","alt":1}]',
            '[{"type":"image","slot":"graph_a","alt":"x","url":"/secret"}]',
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    decode_block_payload(payload)

        self.assertEqual(decode_block_payload("[]"), [])
        self.assertEqual(
            decode_block_payload('[{"type":"text","value":""}]'), []
        )

    def test_decode_keeps_whitespace_only_text_for_the_server_validator(self):
        whitespace_only = [
            {"type": "latex", "value": r"\sqrt{4}", "display": False},
            {"type": "text", "value": " \n\t"},
            {"type": "latex", "value": "x=2", "display": False},
        ]
        decoded = decode_block_payload(encode_block_payload(whitespace_only))
        self.assertEqual(decoded, whitespace_only)
        with self.assertRaises(ValidationError) as caught:
            validate_task_definition(
                kind="number",
                content={"version": 1, "statement": decoded},
                key="0",
            )
        self.assertIn(
            "Текстовый блок должен быть непустой строкой.",
            str(caught.exception),
        )

    def test_decode_rejects_lone_surrogates(self):
        for raw in (
            r'[{"type":"text","value":"\ud800"}]',
            '[{"type":"text","value":"\udfff"}]',
            r'[{"type":"latex","value":"\udfff","display":false}]',
            r'[{"type":"image","slot":"\ud800","alt":"Описание"}]',
            r'[{"type":"image","slot":"graph_a","alt":"\udfff"}]',
            r'[{"type":"text","value":"Текст","\ud800":true}]',
        ):
            with self.subTest(raw=ascii(raw)):
                with self.assertRaisesRegex(ValueError, "Unicode"):
                    decode_block_payload(raw)

    def test_decode_rejects_excessively_nested_json(self):
        for start, end in (("[", "]"), ('{"item":', "}")):
            with self.subTest(start=start):
                raw = start * 10_000 + "null" + end * 10_000
                with self.assertRaisesRegex(ValueError, "вложенный JSON"):
                    decode_block_payload(raw)

    def test_decode_accepts_non_bmp_unicode_and_preserves_line_endings(self):
        raw = r'[{"type":"text","value":"\r\n\r\n  \ud83d\ude00\rстрока\n\t "}]'
        self.assertEqual(
            decode_block_payload(raw),
            [{"type": "text", "value": "\r\n\r\n  😀\rстрока\n\t "}],
        )


class BlockEditorTemplateTests(SimpleTestCase):
    def render(self, blocks):
        return RENDER_EDITOR.render(Context({"blocks": blocks}))

    def test_component_renders_toolbar_dialog_and_safe_initial_blocks(self):
        blocks = [
            {"type": "text", "value": '  <script>alert("x")</script> & текст'},
            {"type": "latex", "value": 'a<b && c>d "x"', "display": False},
            {
                "type": "image",
                "slot": "graph_a",
                "alt": "Прямая <на рисунке>",
                "storage_key": "bank/assets/secret.png",
                "url": "https://example.invalid/chart.png",
            },
            {"type": "text", "value": " \n\t"},
        ]
        rendered = self.render(blocks)

        for text in (
            "Текст",
            "Формула",
            "Рисунок",
            "Конструктор",
            "Пример с корнем",
            "Отменить действие",
            "Начать заново в конструкторе",
            "Развернуть блоки для правки",
            "Внутри текста",
            "Отдельной строкой",
            "Отмена",
            "Вставить формулу",
        ):
            self.assertIn(text, rendered)
        for marker in (
            'data-action="add-text"',
            'data-action="add-formula"',
            'data-action="add-image"',
            'data-action="toggle-blocks"',
            'data-formula-dialog',
            'data-builder',
            'data-source-mode',
            'data-visual-mode',
            'data-formula-source',
            'data-formula-preview',
            'data-formula-confirm',
            'data-formula-cancel',
            'data-placement-inline',
            'data-placement-display',
        ):
            self.assertIn(marker, rendered)

        self.assertNotIn("<script>", rendered)
        self.assertIn(
            "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; текст",
            rendered,
        )
        self.assertIn("a&lt;b &amp;&amp; c&gt;d &quot;x&quot;", rendered)
        self.assertIn("Прямая &lt;на рисунке&gt;", rendered)
        self.assertIn('data-image-slot="graph_a"', rendered)
        self.assertNotIn("<img", rendered)
        self.assertNotIn("secret.png", rendered)
        self.assertNotIn("example.invalid", rendered)
        self.assertNotIn('type="file"', rendered)
        self.assertNotIn("<figcaption", rendered)
        self.assertNotIn("te-image-alt", rendered)
        self.assertNotIn("te-image-label", rendered)
        self.assertNotIn("Иллюстрация:", rendered)
        self.assertNotIn("описание не заполнено", rendered)
        self.assertIn(" \n\t", rendered)

        payload = decode_rendered_payload(rendered)
        self.assertEqual(payload, editor_blocks(blocks))
        self.assertNotIn("storage_key", rendered)
        self.assertNotIn("example.invalid", rendered)

    def test_component_has_no_nested_form_when_used_in_server_form(self):
        rendered = Template(
            '{% load bank_editor %}<form method="post" id="outer">'
            '{% block_editor blocks field="statement" label="Условие" %}'
            "</form>"
        ).render(
            Context(
                {
                    "blocks": [
                        {"type": "text", "value": "Текст"},
                        {"type": "latex", "value": "x=2", "display": False},
                    ]
                }
            )
        )
        self.assertEqual(rendered.lower().count("<form"), 1)
        self.assertIn('id="outer"', rendered)
        self.assertIn('data-formula-dialog', rendered)
        self.assertNotIn('type="submit"', rendered)

    def test_empty_blocks_are_allowed_and_empty_service_text_is_omitted(self):
        for blocks in ([], [{"type": "text", "value": ""}]):
            with self.subTest(blocks=blocks):
                rendered = self.render(blocks)
                self.assertIn("Поле пока не заполнено.", rendered)
                self.assertEqual(decode_rendered_payload(rendered), [])

    def test_damaged_initial_data_locks_the_component_instead_of_dropping_blocks(self):
        for invalid in (
            None,
            '{"broken":',
            [{"type": "text", "value": "Корректный блок"}, {"type": "future"}],
            [{"type": "image", "slot": "graph_a", "alt": 1}],
            [{"type": "text", "value": "\ud800"}],
        ):
            with self.subTest(invalid=ascii(invalid)):
                rendered = self.render(invalid)
                self.assertIn("Начальные данные условия повреждены", rendered)
                self.assertNotIn("Поле пока не заполнено.", rendered)
                self.assertNotIn('data-action="add-text"', rendered)
                with self.assertRaises(ValueError):
                    decode_rendered_payload(rendered)

    def test_label_and_field_are_escaped_in_attributes(self):
        rendered = Template(
            '{% load bank_editor %}'
            '{% block_editor blocks field="statement" label=label %}'
        ).render(
            Context(
                {
                    "blocks": [],
                    "label": 'Условие <"кавычки">',
                }
            )
        )
        self.assertIn('aria-label="Условие &lt;&quot;кавычки&quot;&gt;"', rendered)
        self.assertNotIn('Условие <"кавычки">', rendered)


class EditorAssetsTests(SimpleTestCase):
    def test_assets_use_only_local_katex_display_and_editor_files(self):
        rendered = Template('{% include "bank/editor/assets.html" %}').render(
            Context()
        )
        for path in (
            "/static/vendor/katex/0.19.4/katex.min.css",
            "/static/vendor/katex/0.19.4/katex.min.js",
            "/static/bank/task-display.css",
            "/static/bank/task-display.js",
            "/static/bank/task-editor.css",
            "/static/bank/formula-templates.js",
            "/static/bank/formula-builder.js",
            "/static/bank/task-editor.js",
        ):
            self.assertIn(path, rendered)
        self.assertNotIn("http://", rendered)
        self.assertNotIn("https://", rendered)
        self.assertNotIn("//cdn", rendered)

    def test_editor_assets_exist_and_display_renderer_exports_formula_api(self):
        for asset in (
            "bank/task-editor.css",
            "bank/task-editor.js",
            "bank/formula-templates.js",
            "bank/formula-builder.js",
            "bank/task-display.css",
            "bank/task-display.js",
        ):
            with self.subTest(asset=asset):
                self.assertIsNotNone(finders.find(asset))

        js = Path(finders.find("bank/task-display.js")).read_text(encoding="utf-8")
        self.assertIn("function renderFormula(latex, target, displayMode)", js)
        self.assertIn("renderFormula: renderFormula", js)
        for option in (
            "throwOnError: true",
            "trust: false",
            'output: "htmlAndMathml"',
            "maxExpand: 1000",
            "maxSize: 10",
            "globalGroup: false",
            "macros: {}",
        ):
            self.assertIn(option, js)

        css = Path(finders.find("bank/task-display.css")).read_text(encoding="utf-8")
        inline_rule = re.search(
            r"\.task-blocks \.task-math--inline \{([^}]*)\}", css
        )
        self.assertIsNotNone(inline_rule)
        self.assertIn("display: inline", inline_rule.group(1))
        self.assertIn("white-space: nowrap", inline_rule.group(1))
        self.assertNotIn("overflow", inline_rule.group(1))

    def test_editor_javascript_is_plain_local_safe_and_uses_display_renderer(self):
        js = "\n".join(
            Path(finders.find(f"bank/{asset}.js")).read_text(encoding="utf-8")
            for asset in ("formula-templates", "formula-builder", "task-editor")
        )

        for unsafe in (
            "innerHTML",
            "outerHTML",
            "insertAdjacentHTML",
            "eval(",
            "fetch(",
            "XMLHttpRequest",
            "WebSocket",
            "FileReader",
            "parseLatex",
        ):
            self.assertNotIn(unsafe, js)
        for required in (
            "textContent",
            "renderFormula",
            "assignUniqueIds",
            "createElementNS",
            "dialog.showModal",
            'addEventListener("cancel"',
            "event.altKey",
            'event.code === "Equal"',
            'data-action="add-formula"',
            'data-action="add-image"',
            "URL.createObjectURL",
            "URL.revokeObjectURL",
            "collectFiles",
            "collectReplacementSlots",
            "readImageSources",
            "data-image-source",
            "data-image-input",
            "image/png,image/jpeg",
            "Развернуть блоки для правки",
            "Собрать строку",
            "Между формулами остались только пробелы",
        ):
            self.assertIn(required, js)
        for caption in (
            "<figcaption",
            "te-image-alt",
            "te-image-label",
            "Выбранный рисунок",
            "Сохранённый рисунок",
            "описание не заполнено",
            "Добавить текст…",
            "Предпросмотр выбранного рисунка",
        ):
            self.assertNotIn(caption, js)

        self.assertNotIn("http://", js.replace('"http://www.w3.org/2000/svg"', ""))
        self.assertNotIn("https://", js)

    def test_editor_css_keeps_whitespace_scroll_and_mobile_rules(self):
        css = Path(finders.find("bank/task-editor.css")).read_text(encoding="utf-8")
        for required in (
            "white-space: pre-wrap",
            "overflow-wrap: anywhere",
            "max-width: 100%",
            "appearance: none",
            "overflow-x: auto",
            ".te-block--latex .te-formula-button",
            ".te-run-formula .task-math--error",
            ".te-image-preview",
            ".te-file-label",
            ".te-image-input",
            "@media (max-width: 700px)",
        ):
            self.assertIn(required, css)
        for caption in (
            "figcaption",
            ".te-image-alt",
            ".te-image-label",
            ".te-placeholder",
        ):
            self.assertNotIn(caption, css)
        self.assertNotIn("url(", css)


class BlockEditorTaskEditorTests(TemporaryStorageMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.topic = Topic.objects.create(name="Математика")
        cls.teacher = create_teacher()

    def save_proof(self, content):
        card = {"kind": "extended", "content": content, "key": None}
        slots = validate_task_definition(**card).image_slots
        return bank.create_task(
            actor=self.teacher,
            topic=self.topic,
            grade=11,
            kind="extended",
            source="Собственное задание",
            difficulty=2,
            max_points=2,
            content=content,
            key=None,
            images={slot: uploaded(make_image()) for slot in slots},
        )

    def test_browser_payload_round_trips_through_task_editor_without_writes(self):
        content = deepcopy(PROOF_CARD["content"])
        content["statement"] = [
            {"type": "text", "value": "\r\n\r\n  Первый абзац.\r\tВторой абзац.  "},
            {"type": "latex", "value": r"\frac{\sqrt{49}}{7}", "display": False},
            {
                "type": "text",
                "value": "  После формулы.\n\n\nНовый абзац с  двумя пробелами.",
            },
            {
                "type": "image",
                "slot": "triangle_abc",
                "alt": "  Равнобедренный треугольник ABC\r\n\r\n\tс медианой AM ",
            },
        ]
        task = self.save_proof(content)
        original_content = deepcopy(Task.objects.get(pk=task.pk).content)
        files_before = self.all_files()
        links_before = dict(task.asset_links.values_list("slot", "asset_id"))

        opened = TaskEditor(task=task, actor=self.teacher)
        self.assertEqual(opened.initial["statement"], content["statement"])

        rendered = RENDER_EDITOR.render(
            Context({"blocks": task.content["statement"]})
        )
        decoded = decode_rendered_payload(rendered)
        self.assertEqual(decoded, content["statement"])

        data = deepcopy(opened.initial)
        data["statement"] = decoded
        data["statement"].append({"type": "text", "value": "  Хвост условия."})
        editor = TaskEditor(data, task=task, actor=self.teacher)
        self.assertTrue(editor.is_valid(), editor.errors)
        payload = editor.payload
        self.assertEqual(
            payload["content"]["statement"],
            [
                content["statement"][0],
                content["statement"][1],
                content["statement"][2],
                content["statement"][3],
                {"type": "text", "value": "  Хвост условия."},
            ],
        )
        self.assertEqual(payload["images"], {})
        self.assertEqual(
            payload["assets"],
            {
                slot: task.asset_links.get(slot=slot).asset
                for slot in links_before
            },
        )
        self.assertEqual(Task.objects.get(pk=task.pk).content, original_content)
        self.assertEqual(
            dict(task.asset_links.values_list("slot", "asset_id")), links_before
        )
        self.assertEqual(self.all_files(), files_before)

    def test_browser_payload_preserves_two_spaces_around_inserted_formula_on_new_card(self):
        statement = [
            {"type": "text", "value": "Сторона "},
            {"type": "latex", "value": r"\sqrt{49}", "display": False},
            {"type": "text", "value": " равна 7."},
        ]
        raw_payload = encode_block_payload(statement)
        data = {
            "topic": str(self.topic.pk),
            "grade": "9",
            "kind": "number",
            "source": "Собственное задание",
            "difficulty": "2",
            "answer": "7",
            "statement": decode_block_payload(raw_payload),
        }
        editor = TaskEditor(data)
        self.assertTrue(editor.is_valid(), editor.errors)
        payload = editor.payload
        self.assertEqual(payload["content"]["statement"], statement)
        self.assertEqual(payload["key"], "7")
        self.assertEqual(payload["max_points"], 1)
        self.assertFalse(Task.objects.exists())
        self.assertFalse(Asset.objects.exists())
        self.assertEqual(self.all_files(), [])

    def test_whitespace_only_fragment_between_formulas_is_rejected_by_validator(self):
        task = self.save_proof(deepcopy(PROOF_CARD["content"]))
        opened = TaskEditor(task=task, actor=self.teacher)
        statement = [
            {"type": "latex", "value": r"\sqrt{4}", "display": False},
            {"type": "text", "value": " \n\t"},
            {"type": "latex", "value": "x=2", "display": False},
        ]
        data = deepcopy(opened.initial)
        data["statement"] = decode_block_payload(encode_block_payload(statement))
        self.assertEqual(data["statement"], statement)

        editor = TaskEditor(data, task=task, actor=self.teacher)
        self.assertFalse(editor.is_valid())
        self.assertIn("content.statement[1].value", editor.errors)
        self.assertIn("Текстовый блок должен быть непустой строкой.", editor.errors["content.statement[1].value"][0])
        self.assertEqual(editor.data["statement"], statement)
        self.assertEqual(
            editor.forms["content.statement[1]"]["value"].value(), " \n\t"
        )
        self.assertFalse(editor.payload)
        self.assertEqual(Task.objects.get(pk=task.pk).content, PROOF_CARD["content"])

    def test_errors_keep_paragraphs_and_reopening_through_task_editor_is_read_only(self):
        task = self.save_proof(deepcopy(PROOF_CARD["content"]))
        original = deepcopy(Task.objects.get(pk=task.pk).content)
        files_before = self.all_files()
        assets_before = Asset.objects.count()
        opened = TaskEditor(task=task, actor=self.teacher)
        paragraph = "  Строка один.\n\n  Строка два.\n\n\n  Строка три.\t"
        data = deepcopy(opened.initial)
        data["statement"] = [
            {"type": "text", "value": paragraph},
            {"type": "latex", "value": "x=2", "display": False},
            {"type": "text", "value": " \n "},
            {"type": "image", "slot": "triangle_abc", "alt": "Чертёж"},
        ]
        editor = TaskEditor(data, task=task, actor=self.teacher)
        self.assertFalse(editor.is_valid())
        self.assertIn("content.statement[2].value", editor.errors)
        self.assertEqual(editor.data["statement"][0]["value"], paragraph)
        self.assertEqual(
            editor.forms["content.statement[0]"]["value"].value(), paragraph
        )
        self.assertEqual(
            editor.forms["content.statement[2]"]["value"].value(), " \n "
        )
        self.assertEqual(
            editor.forms["content.statement[3]"]["alt"].value(), "Чертёж"
        )
        self.assertEqual(Task.objects.get(pk=task.pk).content, original)
        self.assertEqual(self.all_files(), files_before)

        reopened = TaskEditor(task=task, actor=self.teacher)
        self.assertEqual(reopened.initial, opened.initial)
        self.assertEqual(
            reopened.initial["statement"],
            PROOF_CARD["content"]["statement"],
        )
        self.assertFalse(
            Task.objects.get(pk=task.pk).content["statement"][0]["value"].startswith(
                "  Строка"
            )
        )
        self.assertEqual(Asset.objects.count(), assets_before)
        self.assertEqual(self.all_files(), files_before)
