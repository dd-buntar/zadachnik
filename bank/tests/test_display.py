import re
from pathlib import Path

from django.contrib.staticfiles import finders
from django.template import Context, Template
from django.test import SimpleTestCase
from django.utils.html import escape

from bank.display import display_blocks
from bank.tests.card_examples import ALL_CARDS, CHOICE_CARD, EXTENDED_CARD, card_copy

RENDER_TEMPLATE = Template(
    "{% load bank_display %}{% render_blocks blocks image_sources=sources %}"
)


def render_blocks(blocks, sources=None):
    return RENDER_TEMPLATE.render(Context({"blocks": blocks, "sources": sources}))


def latex_attribute(value):
    return f'data-latex="{escape(value)}"'


class RenderBlocksTests(SimpleTestCase):
    def test_mixed_statement_preserves_order_whitespace_and_formula_modes(self):
        blocks = [
            {"type": "text", "value": "  До формулы "},
            {"type": "latex", "value": "x^2+1", "display": False},
            {
                "type": "text",
                "value": " после формулы.\n\nНовый абзац:\n  с отступом.",
            },
            {"type": "latex", "value": r"\frac{1}{2}", "display": True},
        ]
        html = render_blocks(blocks)

        self.assertIn(
            '<span class="task-text">  До формулы </span>'
            '<span class="task-math task-math--inline"',
            html,
        )
        self.assertIn(
            " после формулы.\n\nНовый абзац:\n  с отступом.",
            html,
        )
        self.assertIn('data-display="false"', html)
        self.assertIn('data-display="true"', html)
        self.assertIn('class="task-math task-math--display"', html)

        positions = [
            html.index("До формулы"),
            html.index(latex_attribute("x^2+1")),
            html.index("после формулы."),
            html.index(latex_attribute(r"\frac{1}{2}")),
        ]
        self.assertEqual(positions, sorted(positions))

    def test_spaces_around_formula_and_empty_lines_are_not_collapsed(self):
        blocks = [
            {"type": "text", "value": "Слева  "},
            {"type": "latex", "value": "a+b", "display": False},
            {"type": "text", "value": "  справа\n\n\nПосле пустых строк."},
        ]
        html = render_blocks(blocks)

        self.assertIn('<span class="task-text">Слева  </span>', html)
        self.assertIn(latex_attribute("a+b"), html)
        self.assertIn(
            '<span class="task-text">  справа\n\n\nПосле пустых строк.</span>',
            html,
        )

    def test_nested_fraction_root_power_and_system_keep_source_latex(self):
        formulas = [
            r"\frac{\sqrt{x+1}}{y^2}",
            r"\begin{cases} x+y=5 \\ x-y=1 \end{cases}",
        ]
        blocks = [
            {"type": "latex", "value": formulas[0], "display": True},
            {"type": "text", "value": " и "},
            {"type": "latex", "value": formulas[1], "display": False},
        ]
        html = render_blocks(blocks)

        for latex in formulas:
            self.assertIn(latex_attribute(latex), html)
            self.assertIn(f"<code class=\"task-math-source\">{escape(latex)}</code>", html)
        self.assertNotIn("katex-html", html)

    def test_broken_formula_between_valid_blocks_is_still_rendered(self):
        blocks = [
            {"type": "latex", "value": r"\frac{1}{2}", "display": True},
            {"type": "latex", "value": r"\frac{1}{", "display": True},
            {"type": "latex", "value": r"\sqrt{9}=3", "display": True},
        ]
        html = render_blocks(blocks)

        for block in blocks:
            self.assertIn(latex_attribute(block["value"]), html)
        self.assertEqual(html.count("data-task-math"), 3)
        self.assertEqual(html.count('data-math-state="pending"'), 3)

    def test_plain_text_is_escaped_and_markup_is_not_interpreted(self):
        blocks = [
            {"type": "text", "value": '  <script>alert("x")</script> & текст'},
            {"type": "latex", "value": 'a<b && c>d "x"', "display": False},
        ]
        html = render_blocks(blocks)

        self.assertNotIn("<script>", html)
        self.assertIn(
            "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; &amp; текст",
            html,
        )
        self.assertIn(latex_attribute('a<b && c>d "x"'), html)

    def test_image_block_is_placeholder_without_asset_details(self):
        blocks = [
            {
                "type": "image",
                "slot": "graph_a",
                "alt": "Прямая <на рисунке>",
                "storage_key": "bank/assets/2026/12/secret.png",
                "asset_id": 42,
                "url": "https://example.invalid/chart.png",
            }
        ]
        html = render_blocks(blocks)

        self.assertIn('data-image-slot="graph_a"', html)
        self.assertIn("Рисунок недоступен.", html)
        self.assertNotIn("Прямая", html)
        self.assertNotIn("<figcaption", html)
        self.assertNotIn("secret.png", html)
        self.assertNotIn("asset_id", html)
        self.assertNotIn("example.invalid", html)

    def test_image_with_separate_source_uses_description_only_as_alt(self):
        html = render_blocks(
            [{"type": "image", "slot": "graph", "alt": "График <x>"}],
            {"graph": "/authorized/graph"},
        )
        self.assertIn('<img src="/authorized/graph" alt="График &lt;x&gt;">', html)
        self.assertNotIn("<figcaption", html)
        self.assertEqual(html.count("График"), 1)

    def test_component_ignores_whole_card_and_author_data(self):
        card = card_copy(CHOICE_CARD)
        html = render_blocks(card)
        self.assertIn('<div class="task-blocks"></div>', html)
        self.assertNotIn(card["key"], html)
        self.assertNotIn("solution_graph", html)

        statement = card["content"]["statement"]
        html = render_blocks(statement)
        for author_only in (
            card["key"],
            "opt_b",
            "Определите направление ветвей параболы.",
            "Коэффициент при квадрате переменной положительный.",
            "solution_graph",
        ):
            self.assertNotIn(author_only, html)

    def test_display_blocks_drops_unknown_fields(self):
        raw = [
            {
                "type": "text",
                "value": "Текст",
                "key": "secret",
                "solution": "secret solution",
            },
            {
                "type": "latex",
                "value": "x",
                "display": False,
                "owner": "secret owner",
            },
        ]
        self.assertEqual(
            display_blocks(raw),
            [
                {"kind": "text", "text": "Текст"},
                {"kind": "latex", "latex": "x", "display": False},
            ],
        )

    def test_malformed_input_does_not_break_other_blocks(self):
        raw = [
            None,
            {"type": "unknown", "value": "x"},
            {"type": "text", "value": 10},
            {"type": "latex", "value": "x", "display": 0},
            {"type": "latex", "value": "y", "display": True},
        ]
        self.assertEqual(
            display_blocks(raw),
            [{"kind": "latex", "latex": "y", "display": True}],
        )
        self.assertEqual(display_blocks(None), [])
        self.assertEqual(
            render_blocks(None).strip(), '<div class="task-blocks"></div>'
        )

    def test_all_five_reference_cards_render_every_section(self):
        for card in ALL_CARDS:
            content = card["content"]
            sections = ["statement"]
            if "options" in content:
                sections.extend(f"options.{item['id']}" for item in content["options"])
            if "elements" in content:
                sections.extend(f"elements.{item['id']}" for item in content["elements"])
            if "hint" in content:
                sections.append("hint")
            if "criteria" in content:
                sections.append("criteria")
            if "solution" in content:
                sections.append("solution")

            for section in sections:
                with self.subTest(kind=card["kind"], section=section):
                    if section == "statement":
                        blocks = content["statement"]
                    elif section == "hint":
                        blocks = content["hint"]
                    elif section == "criteria":
                        blocks = content["criteria"]
                    elif section == "solution":
                        blocks = content["solution"]
                    elif section.startswith("options."):
                        option_id = section.split(".", 1)[1]
                        blocks = next(
                            item["blocks"] for item in content["options"]
                            if item["id"] == option_id
                        )
                    else:
                        element_id = section.split(".", 1)[1]
                        blocks = next(
                            item["blocks"] for item in content["elements"]
                            if item["id"] == element_id
                        )

                    sources = {
                        block["slot"]: f'/authorized/{block["slot"]}'
                        for block in blocks if block["type"] == "image"
                    }
                    html = render_blocks(blocks, sources)
                    for block in blocks:
                        if block["type"] == "latex":
                            self.assertIn(latex_attribute(block["value"]), html)
                        elif block["type"] == "text":
                            self.assertIn(escape(block["value"]), html)
                        else:
                            self.assertIn(f'alt="{escape(block["alt"])}"', html)
                            self.assertIn(
                                f'data-image-slot="{block["slot"]}"', html
                            )

    def test_extended_statement_has_multi_line_paragraphs(self):
        content = EXTENDED_CARD["content"]
        html = render_blocks(content["statement"])
        self.assertIn(
            "а) Найдите корни уравнения.\n"
            "б) Найдите сумму квадратов его корней.",
            html,
        )


class DisplayAssetsTests(SimpleTestCase):
    def test_assets_template_uses_local_pinned_katex_without_network_urls(self):
        html = Template('{% include "bank/display/assets.html" %}').render(Context())
        for path in (
            "/static/vendor/katex/0.19.4/katex.min.css",
            "/static/vendor/katex/0.19.4/katex.min.js",
            "/static/bank/task-display.css",
            "/static/bank/task-display.js",
        ):
            self.assertIn(path, html)
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertNotIn("//cdn", html)

    def test_katex_bundle_has_version_licenses_and_all_fonts(self):
        for asset in (
            "vendor/katex/0.19.4/katex.min.js",
            "vendor/katex/0.19.4/katex.min.css",
            "vendor/katex/0.19.4/LICENSE",
            "vendor/katex/0.19.4/LICENSE-fonts.txt",
            "vendor/katex/0.19.4/README.md",
            "bank/task-display.css",
            "bank/task-display.js",
        ):
            with self.subTest(asset=asset):
                self.assertIsNotNone(finders.find(asset))

        css_path = Path(finders.find("vendor/katex/0.19.4/katex.min.css"))
        css = css_path.read_text(encoding="utf-8")
        font_urls = set(re.findall(r"url\((fonts/[^)]+)\)", css))
        self.assertEqual(len(font_urls), 60)
        for font_url in font_urls:
            self.assertIsNotNone(
                finders.find("vendor/katex/0.19.4/" + font_url),
                font_url,
            )

        js = Path(finders.find("vendor/katex/0.19.4/katex.min.js")).read_text(
            encoding="utf-8"
        )
        self.assertIn('version:"0.19.4"', js)

    def test_display_css_preserves_whitespace_and_scrolls_long_math(self):
        css = Path(finders.find("bank/task-display.css")).read_text(encoding="utf-8")
        self.assertIn("white-space: pre-wrap", css)
        self.assertIn("overflow-x: auto", css)
        self.assertIn("max-width: 100%", css)

        base_rule = re.search(r"\.task-blocks \.task-math \{([^}]*)\}", css)
        self.assertIsNotNone(base_rule)
        self.assertNotIn("overflow", base_rule.group(1))

        inline_rule = re.search(
            r"\.task-blocks \.task-math--inline \{([^}]*)\}", css
        )
        self.assertIsNotNone(inline_rule)
        self.assertIn("display: inline", inline_rule.group(1))
        self.assertNotIn("overflow", inline_rule.group(1))

        scroll_rule = re.search(
            r"\.task-blocks \.task-math--inline\.task-math--scroll \{([^}]*)\}",
            css,
        )
        self.assertIsNotNone(scroll_rule)
        self.assertIn("overflow-x: auto", scroll_rule.group(1))
        self.assertIn("max-width: 100%", scroll_rule.group(1))

    def test_renderer_options_follow_agreed_safe_configuration(self):
        js = Path(finders.find("bank/task-display.js")).read_text(encoding="utf-8")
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
        self.assertIn("window.katex.render", js)
        self.assertNotIn("renderMathInElement", js)
        self.assertIn("textContent", js)
        self.assertIn("formula.getBoundingClientRect().width", js)
        self.assertIn("task-math--scroll", js)
        self.assertIn('addEventListener("loadingdone"', js)
        self.assertIn('addEventListener("resize"', js)
