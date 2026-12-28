from copy import deepcopy

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from bank.tests.card_examples import (
    ALL_CARDS,
    CHOICE_CARD,
    EXTENDED_CARD,
    MATCHING_CARD,
    NUMBER_CARD,
    PROOF_CARD,
    card_copy,
)
from bank.validators import (
    normalize_numeric_key,
    validate_task_definition,
    validate_task_metadata,
)


class ValidExamplesTests(SimpleTestCase):
    def test_all_five_approved_cards_are_valid(self):
        for card in ALL_CARDS:
            with self.subTest(kind=card["kind"], key=card["key"]):
                result = validate_task_definition(**card_copy(card))
                self.assertEqual(result.content["version"], 1)

    def test_input_is_not_modified_and_whitespace_is_preserved(self):
        card = card_copy(NUMBER_CARD)
        card["content"]["statement"][0]["value"] = "  Первая строка\n\nВторая строка  "
        source = deepcopy(card)
        result = validate_task_definition(**card)
        self.assertEqual(card, source)
        self.assertEqual(
            result.content["statement"][0]["value"],
            "  Первая строка\n\nВторая строка  ",
        )
        self.assertIsNot(result.content, card["content"])


class NumericKeyTests(SimpleTestCase):
    def test_exact_normalization(self):
        cases = {
            "0,5": "0,5",
            "0,50": "0,5",
            "0005": "5",
            " -0,50 ": "-0,5",
            "\u22120,5": "-0,5",
            "-0": "0",
            "+5": "5",
            "000,5000": "0,5",
            "-12,750": "-12,75",
            "0,49999": "0,49999",
            "123456789012345678901234567890,123456789012345678901":
                "123456789012345678901234567890,123456789012345678901",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_numeric_key(raw), expected)

    def test_invalid_numeric_keys_are_not_converted(self):
        invalid = [
            "0.5", ",5", "5,", "1/2", "1 000", "5e1", "1,2,3", "NaN",
            "Infinity", "", "   ", "- 5", None, 5, 0.5, True, ["0,5"],
        ]
        for raw in invalid:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                normalize_numeric_key(raw)

    def test_number_card_key_is_normalized_without_rounding(self):
        card = card_copy(NUMBER_CARD)
        card["key"] = " 000,5000 "
        result = validate_task_definition(**card)
        self.assertEqual(result.key, "0,5")
        card["key"] = "0,49999"
        self.assertEqual(validate_task_definition(**card).key, "0,49999")


class GeneralValidationTests(SimpleTestCase):
    def assertInvalid(self, card, field="content"):
        with self.assertRaises(ValidationError) as caught:
            validate_task_definition(**card)
        self.assertIn(field, caught.exception.message_dict)
        return caught.exception

    def test_root_and_kind_strictness(self):
        card = card_copy(NUMBER_CARD)
        card["content"] = []
        self.assertInvalid(card)
        card["content"] = "{}"
        self.assertInvalid(card)
        card["kind"] = "unknown"
        with self.assertRaises(ValidationError):
            validate_task_definition(**card)

    def test_unsupported_version_and_unknown_fields(self):
        for version in (2, 0, "1", True, None):
            card = card_copy(NUMBER_CARD)
            card["content"]["version"] = version
            self.assertInvalid(card)
        card = card_copy(NUMBER_CARD)
        card["content"]["draft"] = True
        self.assertInvalid(card)
        card = card_copy(NUMBER_CARD)
        card["content"]["statement"][0]["html"] = "<b>text</b>"
        self.assertInvalid(card)
        card = card_copy(CHOICE_CARD)
        card["content"]["options"][0]["extra"] = 1
        self.assertInvalid(card)
        card = card_copy(MATCHING_CARD)
        card["content"]["elements"][0]["extra"] = 1
        self.assertInvalid(card)

    def test_metadata_rejects_wrong_boolean_and_numeric_types(self):
        base = dict(
            kind="number", grade=9, source="Собственное задание",
            difficulty=1, max_points=1,
        )
        validate_task_metadata(**base)
        bad_values = [
            ("grade", True), ("grade", "9"), ("grade", 10),
            ("difficulty", True), ("difficulty", 0), ("difficulty", 6),
            ("max_points", True), ("max_points", 2),
            ("kind", "other"), ("source", "   "), ("source", 1),
        ]
        for field, value in bad_values:
            with self.subTest(field=field, value=value):
                args = {**base, field: value}
                with self.assertRaises(ValidationError):
                    validate_task_metadata(**args)

    def test_max_points_upper_bound_matches_postgres_integer(self):
        base = dict(
            kind="extended", grade=9, source="Собственное задание", difficulty=1,
        )
        validate_task_metadata(**base, max_points=2147483647)
        with self.assertRaises(ValidationError) as caught:
            validate_task_metadata(**base, max_points=2147483648)
        self.assertIn("max_points", caught.exception.message_dict)
        for kind in ("number", "choice", "matching"):
            validate_task_metadata(
                kind=kind, grade=9, source="Собственное задание",
                difficulty=1, max_points=1,
            )
            with self.assertRaises(ValidationError) as caught:
                validate_task_metadata(
                    kind=kind, grade=9, source="Собственное задание",
                    difficulty=1, max_points=2,
                )
            self.assertIn("max_points", caught.exception.message_dict)

    def test_blocks_require_exact_types_and_nonempty_content(self):
        cases = []
        card = card_copy(NUMBER_CARD)
        card["content"]["statement"][0]["value"] = " \n\t "
        cases.append(card)
        card = card_copy(NUMBER_CARD)
        card["content"]["statement"][1]["display"] = 1
        cases.append(card)
        card = card_copy(NUMBER_CARD)
        card["content"]["statement"][1]["value"] = 5
        cases.append(card)
        card = card_copy(NUMBER_CARD)
        card["content"]["statement"] = "text"
        cases.append(card)
        card = card_copy(NUMBER_CARD)
        card["content"]["statement"] = []
        cases.append(card)
        card = card_copy(NUMBER_CARD)
        card["content"]["hint"] = []
        cases.append(card)
        card = card_copy(NUMBER_CARD)
        card["content"]["statement"][0]["type"] = "html"
        cases.append(card)
        for case in cases:
            with self.subTest(case=case):
                self.assertInvalid(case)

    def test_images_require_valid_unique_slots_and_alt(self):
        card = card_copy(CHOICE_CARD)
        card["content"]["options"][0]["blocks"][1]["slot"] = "Bad-Slot"
        self.assertInvalid(card)
        card = card_copy(CHOICE_CARD)
        card["content"]["options"][1]["blocks"][1]["slot"] = "graph_a"
        self.assertInvalid(card)
        card = card_copy(CHOICE_CARD)
        card["content"]["options"][0]["blocks"][1]["slot"] = "same"
        card["content"]["solution"][2]["slot"] = "same"
        self.assertInvalid(card)
        card = card_copy(CHOICE_CARD)
        card["content"]["options"][0]["blocks"][1]["alt"] = ""
        validate_task_definition(**card)
        del card["content"]["options"][0]["blocks"][1]["alt"]
        self.assertInvalid(card, "content")
        card = card_copy(CHOICE_CARD)
        card["content"]["options"][0]["blocks"][1]["alt"] = 12
        self.assertInvalid(card, "content")

    def test_statement_can_contain_only_images_without_descriptions(self):
        card = card_copy(NUMBER_CARD)
        statement = []
        card["content"]["statement"] = statement
        self.assertInvalid(card, "content")
        for slot in ("first", "second"):
            statement.append({"type": "image", "slot": slot, "alt": ""})
            validated = validate_task_definition(**card)
            self.assertEqual(validated.content["statement"], statement)


class ChoiceAndMatchingTests(SimpleTestCase):
    def assertInvalid(self, card, field="content"):
        with self.assertRaises(ValidationError) as caught:
            validate_task_definition(**card)
        self.assertIn(field, caught.exception.message_dict)

    def test_choice_requires_two_unique_options_and_existing_key(self):
        card = card_copy(CHOICE_CARD)
        card["content"]["options"] = card["content"]["options"][:1]
        self.assertInvalid(card)
        card = card_copy(CHOICE_CARD)
        card["content"]["options"][1]["id"] = "opt_a"
        card["key"] = "opt_a"
        self.assertInvalid(card)
        for key in ("missing", 2, ["opt_b"], None, True):
            card = card_copy(CHOICE_CARD)
            card["key"] = key
            self.assertInvalid(card, "key")

    def test_choice_ids_are_stable_when_reordered(self):
        card = card_copy(CHOICE_CARD)
        card["content"]["options"].reverse()
        self.assertEqual(validate_task_definition(**card).key, "opt_b")

    def test_matching_requires_two_elements_and_two_options(self):
        card = card_copy(MATCHING_CARD)
        card["content"]["elements"] = card["content"]["elements"][:1]
        self.assertInvalid(card)
        card = card_copy(MATCHING_CARD)
        card["content"]["options"] = card["content"]["options"][:1]
        self.assertInvalid(card)

    def test_matching_allowed_values_are_checked_and_can_repeat_between_elements(self):
        card = card_copy(MATCHING_CARD)
        card["key"] = {"elem_a": "val_2", "elem_b": "val_2", "elem_c": "val_1"}
        self.assertEqual(validate_task_definition(**card).key, card["key"])

        card = card_copy(MATCHING_CARD)
        card["content"]["elements"][0]["allowed"] = []
        self.assertInvalid(card)
        card = card_copy(MATCHING_CARD)
        card["content"]["elements"][0]["allowed"] = ["val_2", "val_2"]
        self.assertInvalid(card)
        card = card_copy(MATCHING_CARD)
        card["content"]["elements"][0]["allowed"] = ["unknown"]
        self.assertInvalid(card)

    def test_matching_key_requires_exact_element_set_and_allowed_values(self):
        valid = card_copy(MATCHING_CARD)
        valid["key"]["elem_a"] = "val_2"
        validate_task_definition(**valid)
        bad_keys = [
            {"elem_a": "val_2", "elem_b": "val_1"},
            {"elem_a": "val_2", "elem_b": "val_1", "elem_c": "val_3", "elem_x": "val_1"},
            {"elem_a": "val_2", "elem_b": "val_1", "elem_c": "unknown"},
        ]
        for key in bad_keys:
            with self.subTest(key=key):
                card = card_copy(MATCHING_CARD)
                card["key"] = key
                self.assertInvalid(card, "key")
        card = card_copy(MATCHING_CARD)
        card["content"]["elements"][0]["allowed"] = ["val_2"]
        card["key"]["elem_a"] = "val_1"
        self.assertInvalid(card, "key")
        for key in ([], "val_1", None):
            card = card_copy(MATCHING_CARD)
            card["key"] = key
            self.assertInvalid(card, "key")


class ExtendedTests(SimpleTestCase):
    def assertInvalid(self, card, field="content"):
        with self.assertRaises(ValidationError) as caught:
            validate_task_definition(**card)
        self.assertIn(field, caught.exception.message_dict)

    def test_final_answer_requires_criteria_two_options_and_key(self):
        card = card_copy(EXTENDED_CARD)
        del card["content"]["criteria"]
        self.assertInvalid(card)
        card = card_copy(EXTENDED_CARD)
        card["content"]["criteria"] = []
        self.assertInvalid(card)
        card = card_copy(EXTENDED_CARD)
        card["content"]["options"] = card["content"]["options"][:1]
        self.assertInvalid(card)
        for key in ("missing", 1, None, True):
            card = card_copy(EXTENDED_CARD)
            card["key"] = key
            self.assertInvalid(card, "key")

    def test_has_final_answer_must_be_boolean(self):
        for value in (1, 0, "true", None):
            card = card_copy(EXTENDED_CARD)
            card["content"]["has_final_answer"] = value
            self.assertInvalid(card)
            card = card_copy(PROOF_CARD)
            card["content"]["has_final_answer"] = value
            self.assertInvalid(card)

    def test_proof_has_no_options_and_null_key(self):
        valid = card_copy(PROOF_CARD)
        result = validate_task_definition(**valid)
        self.assertIsNone(result.key)
        card = card_copy(PROOF_CARD)
        card["content"]["options"] = card_copy(EXTENDED_CARD)["content"]["options"]
        self.assertInvalid(card)
        for key in ("", "answer", [], {}, 0, False):
            card = card_copy(PROOF_CARD)
            card["key"] = key
            self.assertInvalid(card, "key")

    def test_non_extended_criteria_and_options_for_number_are_unknown(self):
        card = card_copy(NUMBER_CARD)
        card["content"]["criteria"] = [{"type": "text", "value": "0-1"}]
        self.assertInvalid(card)
        card = card_copy(NUMBER_CARD)
        card["content"]["options"] = []
        self.assertInvalid(card)
