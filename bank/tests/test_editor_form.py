import json

from django.core.files.uploadedfile import SimpleUploadedFile
from django.template import Context, Template
from django.utils.datastructures import MultiValueDict
from django.test import SimpleTestCase, TestCase

import bank
from bank.editor import TaskEditor
from bank.editor_blocks import encode_block_payload
from bank.editor_form import (
    BLOCK_LABELS,
    author_form_context,
    decode_task_files,
    decode_task_form,
)
from bank.models import Task, Topic
from bank.tests.card_examples import ALL_CARDS, CHOICE_CARD, MATCHING_CARD, card_copy
from bank.tests.helpers import TemporaryStorageMixin
from bank.tests.test_images import make_image, uploaded
from bank.tests.test_models import create_teacher
from bank.validators import validate_task_definition


def form_post(data):
    scenario = data["kind"]
    if scenario == "extended" and data["has_final_answer"] == "no":
        scenario = "proof"
    return {
        "task_type": scenario,
        **{field: str(data[field]) for field in ("topic", "grade", "difficulty", "source", "max_points")},
        **{section: encode_block_payload(data.get(section, [])) for section in BLOCK_LABELS},
        "numeric_answer": data.get("answer", ""),
        "answer_rows": json.dumps({field: data[field] for field in ("options", "elements", "answer")
                                   if field in data}),
    }


class AuthorFormTransportTests(SimpleTestCase):
    def test_inactive_fields_are_ignored_and_proof_is_extended(self):
        post = {
            "task_type": "proof", "statement": "[]", "hint": "[]", "solution": "[]",
            "criteria": "[]", "answer_rows": "obsolete", "numeric_answer": "0,5",
        }
        data = decode_task_form(post)
        self.assertEqual((data["kind"], data["has_final_answer"]), ("extended", "no"))
        for field in ("answer", "options", "elements"):
            self.assertNotIn(field, data)
        post.update(task_type="number", criteria="obsolete")
        data = decode_task_form(post)
        self.assertEqual(data["answer"], "0,5")
        self.assertNotIn("criteria", data)
        self.assertNotIn("has_final_answer", data)

    def test_missing_answers_are_explicit_and_malformed_rows_fail_cleanly(self):
        post = {
            "task_type": "matching", "statement": "[]", "hint": "[]", "solution": "[]",
            "answer_rows": '{"options":[],"elements":[{"ref":"new-1","allowed":[],"blocks":[]}]}',
        }
        self.assertEqual(decode_task_form(post)["elements"][0]["answer"], "")
        post.update(task_type="choice", answer_rows='{"options":[]}')
        self.assertEqual(decode_task_form(post)["answer"], "")
        for malformed in ('{"options":[null]}', '{"options":[{"ref":"new-1","blocks":[null]}]}', "false"):
            with self.subTest(malformed=malformed), self.assertRaisesRegex(ValueError, "содержимое формы"):
                decode_task_form({**post, "answer_rows": malformed})

    def test_uploaded_files_map_by_block_path_not_shared_file_name(self):
        first = SimpleUploadedFile("same.png", b"first-image", content_type="image/png")
        second = SimpleUploadedFile("same.png", b"second-image", content_type="image/png")
        files = MultiValueDict({
            "content.statement[1]": [first],
            "content.options[0].blocks[2]": [second],
        })
        decoded = decode_task_files(files)
        self.assertEqual(
            set(decoded),
            {"content.statement[1]", "content.options[0].blocks[2]"},
        )
        self.assertIs(decoded["content.statement[1]"], first)
        self.assertIs(decoded["content.options[0].blocks[2]"], second)
        self.assertEqual(decode_task_files(None), {})
        with self.assertRaisesRegex(ValueError, "повторно"):
            decode_task_files(MultiValueDict({
                "content.statement[1]": [
                    SimpleUploadedFile("a.png", b"a", content_type="image/png"),
                    SimpleUploadedFile("b.png", b"b", content_type="image/png"),
                ],
            }))


class AuthorFormIntegrationTests(TemporaryStorageMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.topic = Topic.objects.create(name="Алгебра")
        cls.teacher = create_teacher()

    def save_example(self, example):
        slots = validate_task_definition(**example).image_slots
        return bank.create_task(
            actor=self.teacher, topic=self.topic, grade=9, difficulty=2, source="Свой пример",
            max_points=2 if example["kind"] == "extended" else 1,
            images={slot: uploaded(make_image()) for slot in slots}, **example,
        )

    def test_new_and_existing_cards_of_all_five_scenarios(self):
        for example in ALL_CARDS:
            with self.subTest(kind=example["kind"], key=example["key"]):
                task = self.save_example(example)
                initial = TaskEditor(task=task, actor=self.teacher).initial
                data = decode_task_form(form_post(initial))
                editor = TaskEditor(data, task=task, actor=self.teacher)
                self.assertTrue(editor.is_valid(), editor.errors)
                self.assertEqual(editor.payload["key"], task.key)
                self.assertEqual(editor.payload["content"], task.content)
                self.assertEqual(
                    {slot: asset.pk for slot, asset in editor.payload["assets"].items()},
                    dict(task.asset_links.values_list("slot", "asset_id")),
                )
                self.assertEqual(editor.payload["images"], {})

                # Insert with temporary editor references and no new illustrations.
                new_data = card_copy(data)
                for section in BLOCK_LABELS:
                    if section in new_data:
                        new_data[section] = [block for block in new_data[section] if block["type"] != "image"]
                for row in new_data.get("options", []):
                    row["blocks"] = [block for block in row["blocks"] if block["type"] != "image"]
                    row["ref"] = "new-" + row["ref"]
                for row in new_data.get("elements", []):
                    row["ref"] = "new-" + row["ref"]
                    row["allowed"] = ["new-" + ref for ref in row["allowed"]]
                    row["answer"] = "new-" + row["answer"]
                if new_data["kind"] in ("choice", "extended") and "answer" in new_data:
                    new_data["answer"] = "new-" + new_data["answer"]

                created = TaskEditor(decode_task_form(form_post(new_data)))
                self.assertTrue(created.is_valid(), created.errors)
                for row in created.payload["content"].get("options", []):
                    self.assertTrue(row["id"].startswith("opt_"))
                for row in created.payload["content"].get("elements", []):
                    self.assertTrue(row["id"].startswith("elem_"))
                reopened = bank.create_task(actor=self.teacher, **created.payload)
                self.assertEqual(reopened.key, created.payload["key"])
                if new_data.get("has_final_answer") == "no":
                    self.assertNotIn("options", reopened.content)
                    self.assertTrue(Task.objects.filter(pk=reopened.pk, key__isnull=True).exists())

    def test_cleared_answer_survives_metadata_error_without_falling_back(self):
        for example in (CHOICE_CARD, MATCHING_CARD):
            with self.subTest(kind=example["kind"]):
                task = self.save_example(example)
                initial = TaskEditor(task=task, actor=self.teacher).initial
                if task.kind == "matching":
                    initial["elements"][0]["answer"] = ""
                else:
                    initial["answer"] = ""
                initial["grade"] = "10"
                initial["statement"].append({"type": "latex", "value": r"\sqrt{9}", "display": False})

                editor = TaskEditor(decode_task_form(form_post(initial)), task=task, actor=self.teacher)
                self.assertFalse(editor.is_valid())
                reopened = author_form_context(editor)
                self.assertEqual(reopened["statement"]["blocks"], initial["statement"])
                posted_grade_fixed = {**editor.data, **reopened["answer_rows"], "grade": "9"}
                retry = TaskEditor(decode_task_form(form_post(posted_grade_fixed)), task=task, actor=self.teacher)
                self.assertFalse(retry.is_valid())
                answer = retry.elements[0][0]["answer"] if task.kind == "matching" else retry.answer["answer"]
                self.assertEqual(answer.value(), "")
                self.assertTrue(answer.errors)

    def test_author_template_escapes_contents_and_uses_human_error_labels(self):
        task = self.save_example(CHOICE_CARD)
        initial = TaskEditor(task=task, actor=self.teacher).initial
        initial["statement"] = [{"type": "text", "value": "</script><script>"}]
        initial["options"][1]["blocks"] = []
        initial["answer"] = ""
        editor = TaskEditor(decode_task_form(form_post(initial)), task=task, actor=self.teacher)
        rendered = Template("{% load bank_editor %}{% task_editor_form editor %}").render(
            Context({"editor": editor})
        )
        self.assertIn("Правильный ответ не выбран", rendered)
        self.assertIn("Вариант 2:", rendered)
        self.assertNotIn("content.options[1]", rendered)
        self.assertNotIn("</script><script>", rendered)
        self.assertNotIn("storage_key", rendered)
