from copy import deepcopy

from django.core.exceptions import ValidationError
from django.test import TestCase

import bank
from accounts import AccessDenied
from accounts.models import User
from bank.editor import TaskEditor
from bank.models import Asset, Task, TaskAsset, Topic
from bank.tests.card_examples import (
    ALL_CARDS,
    CHOICE_CARD,
    EXTENDED_CARD,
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
        expected_options = deepcopy(data["options"])
        invalid = self.bound(task, data)
        self.assertFalse(invalid.is_valid())
        self.assertIn("answer", invalid.answer.errors)
        self.assertEqual(invalid.data["options"], expected_options)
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
                expected_data = deepcopy(data)
                editor = self.bound(task, data)
                self.assertFalse(editor.is_valid())
                self.assertIn(field, editor.forms["content.elements[1]"].errors)
                self.assertEqual(editor.data, expected_data)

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
        expected_data = deepcopy(data)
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
        self.assertEqual(editor.forms["content.hint[0]"]["value"].value(), expected_data["hint"][0]["value"])
        self.assertEqual(editor.forms["content.statement[0]"]["value"].value(), expected_data["statement"][0]["value"])
        self.assertEqual(editor.data, expected_data)
        self.assertEqual(Task.objects.get().content, NUMBER_CARD["content"])
        self.assertFalse(TaskAsset.objects.exists())
        self.assertFalse(Asset.objects.exists())
        self.assertEqual(self.all_files(), files_before)

    def test_files_must_target_existing_image_blocks(self):
        task = self.save_example(PROOF_CARD)
        initial = deepcopy(self.opened(task).initial)
        links_before = dict(task.asset_links.values_list("slot", "asset_id"))
        files_before = self.all_files()
        assets_before = Asset.objects.count()
        for path in (
            "content.statement[99]",
            "content.statement[0]",
            "content.statement[1]",
            "content.hint[0]",
            "content.options[0].blocks[0]",
        ):
            with self.subTest(path=path):
                data = deepcopy(initial)
                editor = self.bound(task, data, files={path: uploaded(make_image())})
                self.assertFalse(editor.is_valid())
                self.assertTrue(editor.errors)
                if path in editor.forms:
                    self.assertIn("upload", editor.forms[path].errors)
                else:
                    self.assertIn(path, editor.errors)
                self.assertEqual(
                    dict(task.asset_links.values_list("slot", "asset_id")), links_before
                )
                self.assertEqual(Asset.objects.count(), assets_before)
                self.assertEqual(self.all_files(), files_before)

        payload = self.assert_valid(self.bound(
            task, deepcopy(initial),
            files={"content.statement[3]": uploaded(make_image())},
        ))
        self.assertEqual(set(payload["images"]), {"triangle_abc"})
        self.assertEqual(set(payload["assets"]), {"hint_triangles"})

    def test_files_after_block_delete_and_reorder_must_match(self):
        task = self.save_example(PROOF_CARD)
        original = deepcopy(self.opened(task).initial)
        files_before = self.all_files()

        deleted = deepcopy(original)
        del deleted["statement"][3:5]
        editor = self.bound(
            task, deleted,
            files={"content.statement[3]": uploaded(make_image())},
        )
        self.assertFalse(editor.is_valid())
        self.assertIn("content.statement[3]", editor.errors)

        reordered = deepcopy(original)
        reordered["statement"][0], reordered["statement"][3] = (
            reordered["statement"][3], reordered["statement"][0]
        )
        editor = self.bound(
            task, reordered,
            files={"content.statement[3]": uploaded(make_image())},
        )
        self.assertFalse(editor.is_valid())
        self.assertIn("upload", editor.forms["content.statement[3]"].errors)

        converted = deepcopy(original)
        converted["statement"][3] = {"type": "text", "value": "Замена рисунка текстом"}
        editor = self.bound(
            task, converted,
            files={"content.statement[3]": uploaded(make_image())},
        )
        self.assertFalse(editor.is_valid())
        self.assertIn("upload", editor.forms["content.statement[3]"].errors)

        payload = self.assert_valid(self.bound(
            task, reordered,
            files={"content.statement[0]": uploaded(make_image())},
        ))
        self.assertEqual(set(payload["images"]), {"triangle_abc"})
        self.assertEqual(Task.objects.get(pk=task.pk).content, PROOF_CARD["content"])
        self.assertTrue(set(files_before).issubset(self.all_files()))

    def test_replace_one_image_changes_only_its_asset_binding(self):
        task = self.save_example(CHOICE_CARD)
        old_links = dict(task.asset_links.values_list("slot", "asset_id"))
        files_before = self.all_files()
        assets_count = Asset.objects.count()
        data = deepcopy(self.opened(task).initial)
        replacement = uploaded(make_image())
        editor = self.bound(
            task, data,
            files={"content.options[1].blocks[1]": replacement},
        )
        payload = self.assert_valid(editor)
        self.assertEqual(set(payload["images"]), {"graph_b"})
        self.assertIs(payload["images"]["graph_b"], replacement)
        self.assertEqual(
            {slot: asset.pk for slot, asset in payload["assets"].items()},
            {slot: pk for slot, pk in old_links.items() if slot != "graph_b"},
        )
        self.assertEqual(dict(task.asset_links.values_list("slot", "asset_id")), old_links)
        self.assertEqual(Asset.objects.count(), assets_count)
        self.assertEqual(self.all_files(), files_before)

        updated = bank.update_task(actor=self.teacher, task_id=task.pk, **payload)
        new_links = dict(updated.asset_links.values_list("slot", "asset_id"))
        self.assertNotEqual(new_links["graph_b"], old_links["graph_b"])
        for slot in old_links:
            if slot != "graph_b":
                self.assertEqual(new_links[slot], old_links[slot])
        self.assertEqual(Asset.objects.count(), assets_count + 1)
        self.assertTrue(set(files_before).issubset(self.all_files()))
        self.assertEqual(len(self.all_files()), len(files_before) + 1)

    def test_restore_missing_single_answer_when_other_field_invalid(self):
        for example, old_key in (
            (NUMBER_CARD, "0,5"),
            (CHOICE_CARD, "opt_b"),
            (EXTENDED_CARD, "combo_a"),
        ):
            with self.subTest(kind=example["kind"]):
                task = self.save_example(example)
                data = deepcopy(self.opened(task).initial)
                del data["answer"]
                data["source"] = "   "
                expected = deepcopy(data)
                editor = self.bound(task, data)
                self.assertFalse(editor.is_valid())
                self.assertTrue(editor.metadata.errors)
                self.assertEqual(editor.answer["answer"].value(), old_key)
                self.assertFalse(editor.answer.errors)
                self.assertEqual(editor.data, expected)

                data["source"] = "Источник"
                payload = self.assert_valid(self.bound(task, data))
                self.assertEqual(payload["key"], old_key)

    def test_restore_missing_matching_answers_and_admin_shared_answer(self):
        task = self.save_example(MATCHING_CARD)
        data = deepcopy(self.opened(task).initial)
        for row in data["elements"]:
            del row["answer"]
        data["statement"][0]["value"] = " "
        editor = self.bound(task, data)
        self.assertFalse(editor.is_valid())
        self.assertIn("value", editor.forms["content.statement[0]"].errors)
        for index, row in enumerate(data["elements"]):
            self.assertEqual(
                editor.forms[f"content.elements[{index}]"]["answer"].value(),
                MATCHING_CARD["key"][row["ref"]],
            )
            self.assertFalse(editor.forms[f"content.elements[{index}]"].errors)

        data["statement"][0]["value"] = MATCHING_CARD["content"]["statement"][0]["value"]
        payload = self.assert_valid(self.bound(task, data))
        self.assertEqual(payload["key"], MATCHING_CARD["key"])

        shared = self.save_example(CHOICE_CARD, actor=self.admin)
        shared_data = deepcopy(self.opened(shared, actor=self.admin).initial)
        del shared_data["answer"]
        shared_data["grade"] = 10
        shared_editor = TaskEditor(
            shared_data, task=shared, actor=self.admin
        )
        self.assertFalse(shared_editor.is_valid())
        self.assertIn("grade", shared_editor.metadata.errors)
        self.assertEqual(shared_editor.answer["answer"].value(), "opt_b")
        shared_data["grade"] = 9
        shared_payload = self.assert_valid(TaskEditor(
            shared_data, task=shared, actor=self.admin
        ))
        self.assertEqual(shared_payload["key"], "opt_b")

    def test_proof_has_no_answer_form_or_restoration(self):
        task = self.save_example(PROOF_CARD)
        opened = self.opened(task)
        self.assertIsNone(opened.answer)
        self.assertNotIn("answer", opened.initial)
        self.assertNotIn("key", opened.forms)
        data = deepcopy(opened.initial)
        data["answer"] = "stale"
        data["criteria"][0]["value"] = " "
        editor = self.bound(task, data)
        self.assertFalse(editor.is_valid())
        self.assertIsNone(editor.answer)
        data["criteria"][0]["value"] = PROOF_CARD["content"]["criteria"][0]["value"]
        payload = self.assert_valid(self.bound(task, data))
        self.assertIsNone(payload["key"])

    def test_explicit_answer_is_not_restored_or_overwritten(self):
        number = self.save_example(NUMBER_CARD)
        data = deepcopy(self.opened(number).initial)
        data["answer"] = ""
        editor = self.bound(number, data)
        self.assertFalse(editor.is_valid())
        self.assertEqual(editor.answer["answer"].value(), "")
        self.assertIn("answer", editor.answer.errors)
        data["answer"] = "bad"
        editor = self.bound(number, data)
        self.assertFalse(editor.is_valid())
        self.assertEqual(editor.answer["answer"].value(), "bad")
        self.assertIn("answer", editor.answer.errors)
        data["answer"] = "2"
        self.assertEqual(self.assert_valid(self.bound(number, data))["key"], "2")

        choice = self.save_example(CHOICE_CARD)
        data = deepcopy(self.opened(choice).initial)
        data["answer"] = ""
        editor = self.bound(choice, data)
        self.assertFalse(editor.is_valid())
        self.assertEqual(editor.answer["answer"].value(), "")
        self.assertIn("answer", editor.answer.errors)
        data["answer"] = "missing"
        editor = self.bound(choice, data)
        self.assertFalse(editor.is_valid())
        self.assertEqual(editor.answer["answer"].value(), "missing")
        self.assertIn("answer", editor.answer.errors)
        data["answer"] = "opt_a"
        self.assertEqual(self.assert_valid(self.bound(choice, data))["key"], "opt_a")

        matching = self.save_example(MATCHING_CARD)
        data = deepcopy(self.opened(matching).initial)
        data["elements"][0]["answer"] = ""
        del data["elements"][1]["answer"]
        editor = self.bound(matching, data)
        self.assertFalse(editor.is_valid())
        first = editor.forms["content.elements[0]"]
        second = editor.forms["content.elements[1]"]
        self.assertEqual(first["answer"].value(), "")
        self.assertIn("answer", first.errors)
        self.assertEqual(second["answer"].value(), "val_3")
        self.assertFalse(second.errors)
        data["elements"][0]["answer"] = "val_1"
        self.assertEqual(
            self.assert_valid(self.bound(matching, data))["key"]["elem_a"], "val_1"
        )

        extended = self.save_example(EXTENDED_CARD)
        data = deepcopy(self.opened(extended).initial)
        data["answer"] = ""
        editor = self.bound(extended, data)
        self.assertFalse(editor.is_valid())
        self.assertEqual(editor.answer["answer"].value(), "")
        self.assertIn("answer", editor.answer.errors)
        data["answer"] = "combo_b"
        self.assertEqual(self.assert_valid(self.bound(extended, data))["key"], "combo_b")

    def test_no_restore_for_removed_options_invalid_allowed_and_kind_change(self):
        choice = self.save_example(CHOICE_CARD)
        data = deepcopy(self.opened(choice).initial)
        del data["answer"]
        data["options"].pop(1)
        editor = self.bound(choice, data)
        self.assertFalse(editor.is_valid())
        self.assertNotEqual(editor.answer["answer"].value(), "opt_b")
        self.assertIn("answer", editor.answer.errors)

        matching = self.save_example(MATCHING_CARD)
        data = deepcopy(self.opened(matching).initial)
        del data["elements"][0]["answer"]
        data["elements"][0]["allowed"] = ["val_1", "val_3"]
        editor = self.bound(matching, data)
        self.assertFalse(editor.is_valid())
        form = editor.forms["content.elements[0]"]
        self.assertNotEqual(form["answer"].value(), "val_2")
        self.assertIn("answer", form.errors)

        data = deepcopy(self.opened(matching).initial)
        del data["elements"][0]["answer"]
        data["options"] = [row for row in data["options"] if row["ref"] != "val_2"]
        for row in data["elements"]:
            row["allowed"] = [value for value in row["allowed"] if value != "val_2"]
        editor = self.bound(matching, data)
        self.assertFalse(editor.is_valid())
        form = editor.forms["content.elements[0]"]
        self.assertNotEqual(form["answer"].value(), "val_2")
        self.assertIn("answer", form.errors)

        data = deepcopy(self.opened(choice).initial)
        data["kind"] = "number"
        data["max_points"] = ""
        del data["answer"]
        editor = self.bound(choice, data)
        self.assertFalse(editor.is_valid())
        self.assertNotEqual(editor.answer["answer"].value(), "opt_b")
        self.assertIn("answer", editor.answer.errors)

        extended = self.save_example(EXTENDED_CARD)
        data = deepcopy(self.opened(extended).initial)
        data["has_final_answer"] = "no"
        del data["answer"]
        payload = self.assert_valid(self.bound(extended, data))
        self.assertIsNone(payload["key"])
        self.assertNotIn("options", payload["content"])

    def test_duplicate_refs_are_reported_without_writing(self):
        choice = self.save_example(CHOICE_CARD)
        data = deepcopy(self.opened(choice).initial)
        data["options"][2]["ref"] = "opt_a"
        data["source"] = " "
        expected = deepcopy(data)
        editor = self.bound(choice, data)
        self.assertFalse(editor.is_valid())
        self.assertTrue(editor.metadata.errors.get("source"))
        self.assertTrue(editor.forms["content.options[2]"].errors.get("__all__"))
        self.assertEqual(editor.data, expected)

        matching = self.save_example(MATCHING_CARD)
        data = deepcopy(self.opened(matching).initial)
        data["elements"][2]["ref"] = "elem_a"
        expected = deepcopy(data)
        editor = self.bound(matching, data)
        self.assertFalse(editor.is_valid())
        self.assertTrue(editor.forms["content.elements[2]"].errors.get("__all__"))
        self.assertEqual(editor.data, expected)
        self.assertEqual(Task.objects.count(), 2)

    def test_duplicate_slot_across_sections_is_reported_on_block(self):
        task = self.save_example(PROOF_CARD)
        data = deepcopy(self.opened(task).initial)
        data["solution"].append(
            {"type": "image", "slot": "triangle_abc", "alt": "Дубликат"}
        )
        files_before = self.all_files()
        links_before = dict(task.asset_links.values_list("slot", "asset_id"))
        editor = self.bound(
            task, data,
            files={"content.solution[4]": uploaded(make_image())},
        )
        self.assertFalse(editor.is_valid())
        self.assertIn("slot", editor.forms["content.solution[4]"].errors)
        self.assertEqual(dict(task.asset_links.values_list("slot", "asset_id")), links_before)
        self.assertEqual(self.all_files(), files_before)

    def test_foreign_slot_with_new_file_is_rejected(self):
        foreign = self.save_example(CHOICE_CARD, actor=self.other_teacher)
        foreign_links = dict(foreign.asset_links.values_list("slot", "asset_id"))
        task = self.save_example(PROOF_CARD)
        data = deepcopy(self.opened(task).initial)
        data["statement"][3]["slot"] = "graph_a"
        files_before = self.all_files()
        editor = self.bound(
            task, data,
            files={"content.statement[3]": uploaded(make_image())},
        )
        self.assertFalse(editor.is_valid())
        self.assertIn("upload", editor.forms["content.statement[3]"].errors)
        self.assertEqual(dict(foreign.asset_links.values_list("slot", "asset_id")), foreign_links)
        self.assertEqual(Task.objects.get(pk=task.pk).content, PROOF_CARD["content"])
        self.assertEqual(self.all_files(), files_before)

    def test_max_points_postgres_integer_boundary(self):
        task = self.save_example(EXTENDED_CARD)
        data = deepcopy(self.opened(task).initial)
        data["max_points"] = str(2147483647)
        payload = self.assert_valid(self.bound(task, data))
        self.assertEqual(payload["max_points"], 2147483647)
        updated = bank.update_task(actor=self.teacher, task_id=task.pk, **payload)
        self.assertEqual(updated.max_points, 2147483647)

        data = deepcopy(self.opened(updated).initial)
        data["max_points"] = str(2147483648)
        editor = self.bound(updated, data)
        self.assertFalse(editor.is_valid())
        self.assertIn("max_points", editor.metadata.errors)
        self.assertIn("max_points", editor.errors)
        self.assertEqual(Task.objects.get(pk=task.pk).max_points, 2147483647)

        card = card_copy(EXTENDED_CARD)
        overrides = task_data(**card)
        overrides["max_points"] = 2147483648
        with self.assertRaises(ValidationError) as caught:
            bank.update_task(
                actor=self.teacher, task_id=task.pk, topic=self.topic, **overrides
            )
        self.assertIn("max_points", caught.exception.message_dict)
        self.assertEqual(Task.objects.get(pk=task.pk).max_points, 2147483647)

        data["max_points"] = "2"
        self.assertEqual(self.bound(updated, data).is_valid(), True)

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
