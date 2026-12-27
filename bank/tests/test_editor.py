from copy import deepcopy

from django.test import TestCase

import bank
from accounts import AccessDenied
from accounts.models import User
from bank.editor import TaskEditor
from bank.models import Asset, Task, TaskAsset, Topic
from bank.tests.card_examples import (
    ALL_CARDS,
    CHOICE_CARD,
    MATCHING_CARD,
    NUMBER_CARD,
    PROOF_CARD,
    card_copy,
)
from bank.tests.helpers import TemporaryStorageMixin
from bank.tests.test_images import make_image, uploaded
from bank.tests.test_models import create_teacher, task_data
from bank.validators import validate_task_definition


class TaskEditorTests(TemporaryStorageMixin, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.topic = Topic.objects.create(name="Математика")
        cls.teacher = create_teacher()
        cls.other_teacher = create_teacher("other")
        cls.admin = User.objects.create_user("admin", role=User.Role.ADMIN, is_staff=True)

    def save_example(self, example, *, actor=None):
        card = card_copy(example)
        slots = validate_task_definition(**card).image_slots
        data = task_data(**card)
        if card["kind"] == "extended":
            data["max_points"] = 2
        return bank.create_task(
            actor=self.teacher if actor is None else actor, topic=self.topic,
            images={slot: uploaded(make_image()) for slot in slots}, **data,
        )

    def opened(self, task, *, actor=None):
        return TaskEditor(task=task, actor=self.teacher if actor is None else actor)

    def bound(self, task, data, **kwargs):
        return TaskEditor(data, task=task, actor=self.teacher, **kwargs)

    def assert_valid(self, editor):
        self.assertTrue(editor.is_valid(), editor.errors)
        return editor.payload

    def test_round_trip_all_five_cards(self):
        for example in ALL_CARDS:
            with self.subTest(kind=example["kind"], key=example["key"]):
                task = self.save_example(example)
                files_before = self.all_files()
                opened = self.opened(task)
                self.assertFalse(opened.is_valid())
                payload = self.assert_valid(self.bound(task, opened.initial))
                for field in ("topic", "grade", "kind", "source", "difficulty", "max_points", "content", "key"):
                    self.assertEqual(payload[field], getattr(task, field))
                self.assertEqual(payload["content"], example["content"])
                self.assertEqual(payload["key"], example["key"])
                self.assertEqual(
                    {slot: asset.pk for slot, asset in payload["assets"].items()},
                    dict(task.asset_links.values_list("slot", "asset_id")),
                )
                self.assertEqual(payload["images"], {})
                self.assertEqual(self.all_files(), files_before)

    def test_new_card_preserves_inline_formula_and_adjacent_text(self):
        data = {
            "topic": str(self.topic.pk), "grade": "9", "kind": "number",
            "source": " Свой пример ", "difficulty": "2", "answer": "0",
            "statement": [
                {"type": "text", "value": "  Дано\n\nВычислите "},
                {"type": "latex", "value": r" \frac{1}{2}-\frac{1}{2} ", "display": False},
                {"type": "text", "value": " по рисунку.\n  Обоснуйте."},
                {"type": "image", "alt": "Шкала", "storage_key": "client/path", "asset_id": 99},
            ],
            "owner": self.other_teacher.pk, "role": "admin", "key": "19",
        }
        image = uploaded(make_image())
        payload = self.assert_valid(TaskEditor(data, files={"content.statement[3]": image}))
        blocks = payload["content"]["statement"]
        self.assertEqual(blocks[:3], data["statement"][:3])
        self.assertEqual(blocks[3], {"type": "image", "alt": "Шкала", "slot": blocks[3]["slot"]})
        self.assertEqual(payload["images"], {blocks[3]["slot"]: image})
        self.assertEqual(payload["key"], "0")
        self.assertEqual(payload["max_points"], 1)
        self.assertNotIn("owner", payload)
        self.assertNotIn("role", payload)
        self.assertFalse(Task.objects.exists())
        self.assertFalse(Asset.objects.exists())
        self.assertEqual(self.all_files(), [])

        task = bank.create_task(actor=self.teacher, **payload)
        opened = self.opened(task)
        self.assertEqual(opened.initial["answer"], "0")
        self.assertEqual(opened.initial["statement"], blocks)
        self.assertEqual(task.owner_id, self.teacher.pk)

    def test_reorder_options_and_replace_deleted_answer_explicitly(self):
        task = self.save_example(CHOICE_CARD)
        data = self.opened(task).initial
        del data["answer"]
        data["options"].reverse()
        payload = self.assert_valid(self.bound(task, data))
        self.assertEqual(payload["content"]["options"], list(reversed(CHOICE_CARD["content"]["options"])))
        self.assertEqual(payload["key"], "opt_b")

        data["options"].pop(1)
        invalid = self.bound(task, data)
        self.assertFalse(invalid.is_valid())
        self.assertIn("answer", invalid.answer.errors)
        self.assertEqual(invalid.data["options"], data["options"])
        data["answer"] = ""
        self.assertFalse(self.bound(task, data).is_valid())
        data["options"].append({"ref": "new-row", "blocks": [{"type": "text", "value": "Другой график"}]})
        data["answer"] = "new-row"
        payload = self.assert_valid(self.bound(task, data))
        self.assertEqual(payload["key"], payload["content"]["options"][-1]["id"])
        self.assertNotEqual(payload["key"], "new-row")
        self.assertNotIn("graph_b", payload["assets"])

    def test_matching_order_allowed_values_and_repeated_answer(self):
        task = self.save_example(MATCHING_CARD)
        data = self.opened(task).initial
        data["options"].reverse()
        data["elements"].reverse()
        for row in data["elements"]:
            del row["answer"]
        payload = self.assert_valid(self.bound(task, data))
        self.assertEqual(payload["key"], MATCHING_CARD["key"])
        self.assertEqual(payload["content"]["elements"], list(reversed(MATCHING_CARD["content"]["elements"])))
        self.assertEqual(payload["content"]["options"], list(reversed(MATCHING_CARD["content"]["options"])))

        for row in data["elements"]:
            row["allowed"] = ["val_1", "val_2"]
            row["answer"] = "val_2"
        payload = self.assert_valid(self.bound(task, data))
        self.assertEqual(payload["key"], {row["ref"]: "val_2" for row in data["elements"]})

    def test_matching_reports_errors_on_affected_elements(self):
        task = self.save_example(MATCHING_CARD)
        initial = self.opened(task).initial
        for allowed, answer, field in (
            (["val_1"], "val_2", "answer"),
            (["val_1", "val_1"], "val_1", "allowed"),
            (["missing"], "val_2", "allowed"),
            ([], "", "allowed"),
        ):
            with self.subTest(allowed=allowed, answer=answer):
                data = deepcopy(initial)
                data["elements"][1].update(allowed=allowed, answer=answer)
                editor = self.bound(task, data)
                self.assertFalse(editor.is_valid())
                self.assertIn(field, editor.forms["content.elements[1]"].errors)
                self.assertEqual(editor.data["elements"][0], initial["elements"][0])

    def test_change_kind_and_final_answer_mode(self):
        task = self.save_example(CHOICE_CARD)
        data = self.opened(task).initial
        data.update(kind="extended", has_final_answer="no", max_points=2,
                    criteria=[{"type": "text", "value": "Обоснование"}])
        payload = self.assert_valid(self.bound(task, data))
        self.assertEqual(payload["kind"], "extended")
        self.assertIsNone(payload["key"])
        self.assertNotIn("options", payload["content"])
        self.assertEqual(set(payload["assets"]), {"solution_graph"})

        data["has_final_answer"] = "yes"
        del data["answer"]
        self.assertFalse(self.bound(task, data).is_valid())
        data["answer"] = "opt_a"
        self.assertEqual(self.assert_valid(self.bound(task, data))["key"], "opt_a")

        data.update(kind="number", max_points="", answer="−0,00")
        payload = self.assert_valid(self.bound(task, data))
        self.assertEqual(payload["key"], "0")
        self.assertEqual(payload["max_points"], 1)
        self.assertNotIn("criteria", payload["content"])
        self.assertNotIn("has_final_answer", payload["content"])
        self.assertEqual(task.kind, "choice")

    def test_replace_remove_and_add_images_in_different_sections(self):
        task = self.save_example(PROOF_CARD)
        old_links = dict(task.asset_links.values_list("slot", "asset_id"))
        files_before = self.all_files()
        data = self.opened(task).initial
        data["hint"].pop()
        data["solution"].append({"type": "image", "alt": "Решение"})
        data["criteria"].append({"type": "image", "alt": "Критерии"})
        uploads = {
            "content.statement[3]": uploaded(make_image()),
            "content.solution[4]": uploaded(make_image()),
            "content.criteria[1]": uploaded(make_image()),
        }
        payload = self.assert_valid(self.bound(task, data, files=uploads))
        self.assertEqual(payload["assets"], {})
        self.assertEqual(len(payload["images"]), 3)
        self.assertIs(payload["images"]["triangle_abc"], uploads["content.statement[3]"])
        self.assertNotIn("hint_triangles", payload["images"])
        self.assertEqual(self.all_files(), files_before)
        self.assertEqual(dict(task.asset_links.values_list("slot", "asset_id")), old_links)

        updated = bank.update_task(actor=self.teacher, task_id=task.pk, **payload)
        self.assertEqual(set(updated.asset_links.values_list("slot", flat=True)), set(payload["images"]))
        self.assertTrue(set(files_before).issubset(self.all_files()))

    def test_bad_image_or_block_does_not_write_and_keeps_other_inputs(self):
        task = self.save_example(NUMBER_CARD)
        data = self.opened(task).initial
        data["hint"] = [{"type": "text", "value": " \n "}]
        data["statement"].append({"type": "image", "alt": "График"})
        files_before = self.all_files()
        editor = self.bound(task, data, files={
            "content.statement[2]": uploaded(make_image()[:-8]),
        })
        self.assertFalse(editor.is_valid())
        self.assertIn("upload", editor.forms["content.statement[2]"].errors)
        self.assertEqual(editor.forms["content.statement[2]"]["alt"].value(), "График")
        editor = self.bound(task, data, files={"content.statement[2]": uploaded(make_image())})
        self.assertFalse(editor.is_valid())
        self.assertIn("value", editor.forms["content.hint[0]"].errors)
        self.assertEqual(editor.forms["content.hint[0]"]["value"].value(), " \n ")
        self.assertEqual(editor.forms["content.statement[0]"]["value"].value(), data["statement"][0]["value"])
        self.assertEqual(Task.objects.get().content, NUMBER_CARD["content"])
        self.assertFalse(TaskAsset.objects.exists())
        self.assertFalse(Asset.objects.exists())
        self.assertEqual(self.all_files(), files_before)

    def test_edit_access_and_foreign_image_reference(self):
        personal = self.save_example(PROOF_CARD)
        shared = self.save_example(CHOICE_CARD, actor=self.admin)
        for task, actor in (
            (personal, self.other_teacher), (personal, self.admin), (shared, self.teacher),
        ):
            with self.subTest(actor=actor.username), self.assertRaises(AccessDenied):
                self.opened(task, actor=actor)
        data = self.opened(shared, actor=self.admin).initial
        self.assert_valid(TaskEditor(data, task=shared, actor=self.admin))
        data["statement"].append({"type": "image", "slot": "triangle_abc", "alt": "Подмена"})
        editor = TaskEditor(data, task=shared, actor=self.admin)
        self.assertFalse(editor.is_valid())
        self.assertIn("upload", editor.forms["content.statement[3]"].errors)
