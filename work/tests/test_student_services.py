from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from threading import Event
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.test import TransactionTestCase

from accounts import AccessDenied, AccessReason
from accounts.models import Student, User
from bank import create_task, update_task
from bank.models import Topic
from bank.services import create_template
from bank.tests.card_examples import CHOICE_CARD, EXTENDED_CARD, MATCHING_CARD, NUMBER_CARD, card_copy
from bank.tests.helpers import TemporaryStorageMixin
from bank.tests.test_images import make_image, uploaded
from bank.validators import validate_task_definition
from work import check_answer, issue, open_assignment, save_draft, skip_answer, unskip_answer
from work.models import Answer, Assignment, Attempt, Operation, Stage


class StudentServiceTests(TemporaryStorageMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.teacher = User.objects.create_user("teacher", "teacher@example.org", role=User.Role.TEACHER)
        self.student = self.make_student("student")
        self.number = self.task_fields(NUMBER_CARD)
        self.task = create_task(**self.number)

    def make_student(self, username):
        user = User.objects.create_user(username, role=User.Role.STUDENT)
        return Student.objects.create(user=user, teacher=self.teacher, initial="А", grade=9)

    def task_fields(self, card):
        topic, _ = Topic.objects.get_or_create(name="Алгебра")
        return {
            "actor": self.teacher, "topic": topic, "grade": 9, "source": "Источник",
            "difficulty": 2, "max_points": 1, **card_copy(card),
            "images": {slot: uploaded(make_image()) for slot in validate_task_definition(**card).image_slots},
        }

    def assign(self, *tasks, limit=2):
        template_id = create_template(
            actor=self.teacher, title="Шаблон", description="", direction="oge",
            kind="mixed", task_ids=[task.pk for task in tasks or (self.task,)],
        )
        return issue(
            actor=self.teacher, template_id=template_id, student_ids=[self.student.pk],
            attempt_limit=limit, pages_required=False, due_on=None, request_id=uuid4(),
        )["assignment_ids"][0]

    def target(self, pk, *, position=1, version=0):
        return {
            "actor": self.student.user, "assignment_id": pk, "stage_number": 1,
            "position": position, "expected_version": version,
        }

    def check(self, pk, value, *, position=1, version=0):
        return check_answer(
            **self.target(pk, position=position, version=version), value=value, request_id=uuid4(),
        )

    def assert_rejected(self, code, service, **kwargs):
        with self.assertRaises(ValidationError) as rejected:
            service(**kwargs)
        self.assertEqual(rejected.exception.code, code)

    def test_t04_wrong_then_correct_and_attempts_exhausted_independently(self):
        other = create_task(**self.task_fields(NUMBER_CARD))
        pk = self.assign(self.task, other)
        initial = open_assignment(actor=self.student.user, assignment_id=pk)
        self.assertEqual(initial["status"], Assignment.Status.IN_PROGRESS)
        self.assertEqual(initial["progress"], {"total": 2, "completed": 0, "correct": 0})

        wrong = self.check(pk, "7")
        right = self.check(pk, " 0,50 ", version=wrong["version"])
        self.assertTrue(right["correct"])
        self.assertEqual(right["progress"], {"total": 2, "completed": 1, "correct": 1})
        wrong = self.check(pk, "7", position=2)
        self.assertEqual(wrong["attempts_left"], 1)
        exhausted = self.check(pk, "7", position=2, version=wrong["version"])
        self.assertEqual(exhausted["state"], Answer.State.EXHAUSTED)
        self.assert_rejected(
            "answer_closed", self.check, pk=pk, value="0,5", position=2, version=exhausted["version"],
        )

        reopened = open_assignment(actor=User.objects.get(pk=self.student.user_id), assignment_id=pk)
        self.assertEqual(reopened["status"], Assignment.Status.IN_PROGRESS)
        self.assertEqual(reopened["progress"], {"total": 2, "completed": 2, "correct": 1})
        self.assertEqual([row["attempts_used"] for row in reopened["answers"]], [2, 2])
        self.assertEqual([row["value"] for row in reopened["answers"]], [" 0,50 ", None])
        self.assertEqual(
            list(Attempt.objects.order_by("answer__item__position", "ordinal").values_list("ordinal", "correct")),
            [(1, False), (2, True), (1, False), (2, False)],
        )

    def test_attempt_limits_one_three_and_unlimited(self):
        for limit in (1, 3, None):
            with self.subTest(limit=limit):
                pk = self.assign(limit=limit)
                open_assignment(actor=self.student.user, assignment_id=pk)
                for version in range(limit or 4):
                    result = self.check(pk, "7", version=version)
                expected_state = Answer.State.OPEN if limit is None else Answer.State.EXHAUSTED
                self.assertEqual(result["state"], expected_state)
                self.assertEqual(result["attempts_left"], None if limit is None else 0)

    def test_t10_bad_number_format_does_not_spend_attempt_or_clear_draft(self):
        pk = self.assign()
        open_assignment(actor=self.student.user, assignment_id=pk)
        result = save_draft(**self.target(pk), value="0.5")
        for value in ("0.5", ",5", "5,", "1/2", "1 000", "5e1", "٥", "", 0.5, None):
            with self.subTest(value=value):
                self.assert_rejected("answer_format", self.check, pk=pk, value=value, version=result["version"])
        self.assertFalse(Attempt.objects.exists())
        self.assertFalse(Operation.objects.filter(kind=Operation.Kind.CHECK_ANSWER).exists())
        self.assertEqual(Answer.objects.values_list("value", "version").get(), ("0.5", result["version"]))

    def test_t11_numeric_comparison_is_exact_and_uses_issued_key(self):
        pk = self.assign()
        update_task(task_id=self.task.pk, **(self.number | {"key": "0,49999"}))
        open_assignment(actor=self.student.user, assignment_id=pk)
        wrong = self.check(pk, "0,49999")
        self.assertFalse(wrong["correct"])
        self.assertTrue(self.check(pk, "0,5", version=wrong["version"])["correct"])

        for key, value in (("-0,5", " -0,50 "), ("-0,5", "−0,5"), ("5", "+5"), ("5", "0005"), ("0", "-0")):
            with self.subTest(value=value):
                task = create_task(**self.task_fields(NUMBER_CARD) | {"key": key})
                pk = self.assign(task)
                open_assignment(actor=self.student.user, assignment_id=pk)
                self.assertTrue(self.check(pk, value)["correct"])

    def test_t12_matching_checks_every_element_at_once_and_choice_uses_snapshot_ids(self):
        match = create_task(**self.task_fields(MATCHING_CARD))
        choice = create_task(**self.task_fields(CHOICE_CARD))
        pk = self.assign(match, choice)
        open_assignment(actor=self.student.user, assignment_id=pk)
        draft = save_draft(**self.target(pk), value={"elem_a": "val_2"})
        self.assert_rejected("answer_format", self.check, pk=pk, value={"elem_a": "val_2"}, version=draft["version"])
        self.assert_rejected("answer_format", self.check, pk=pk, value="foreign", position=2)

        wrong = self.check(pk, {"elem_a": "val_3", "elem_b": "val_2", "elem_c": "val_1"}, version=draft["version"])
        self.assertEqual(wrong["attempts_used"], 1)
        self.assertFalse(wrong["correct"])
        right = self.check(pk, {"elem_c": "val_1", "elem_b": "val_3", "elem_a": "val_2"}, version=wrong["version"])
        self.assertTrue(right["correct"])
        self.assertFalse(self.check(pk, "opt_a", position=2)["correct"])
        self.assertTrue(self.check(pk, "opt_b", position=2, version=1)["correct"])

    def test_t14_draft_survives_reopen_without_progress_and_skip_is_reversible(self):
        pk = self.assign()
        self.assert_rejected("assignment_not_open", save_draft, **self.target(pk), value="-")
        open_assignment(actor=self.student.user, assignment_id=pk)
        draft = save_draft(**self.target(pk), value="-")
        reopened = open_assignment(actor=User.objects.get(pk=self.student.user_id), assignment_id=pk)
        self.assertEqual(reopened["answers"][0]["value"], "-")
        self.assertEqual(reopened["progress"]["completed"], 0)
        skipped = skip_answer(**self.target(pk, version=draft["version"]))
        self.assertEqual(skipped["progress"], {"total": 1, "completed": 1, "correct": 0})
        self.assert_rejected("answer_conflict", save_draft, **self.target(pk, version=draft["version"]), value="1")
        self.assert_rejected("answer_closed", self.check, pk=pk, value="1", version=skipped["version"])
        resumed = unskip_answer(**self.target(pk, version=skipped["version"]))
        self.assertEqual(resumed["progress"], {"total": 1, "completed": 0, "correct": 0})
        self.assertEqual(Answer.objects.get().value, "-")
        self.assertFalse(Attempt.objects.exists())

    def test_t17_replay_after_correct_and_request_id_conflict(self):
        pk = self.assign()
        open_assignment(actor=self.student.user, assignment_id=pk)
        payload = self.target(pk) | {"value": "0,5", "request_id": uuid4()}
        result = check_answer(**payload)
        self.assertEqual(check_answer(**payload), result)
        self.assert_rejected("request_conflict", check_answer, **(payload | {"value": "1"}))
        self.assertEqual(Attempt.objects.count(), 1)
        self.assertEqual(
            set(Operation.objects.get(kind=Operation.Kind.CHECK_ANSWER).result),
            {"correct", "state", "version", "attempts_used", "attempts_left", "progress"},
        )
        Assignment.objects.filter(pk=pk).update(status=Assignment.Status.SUBMITTED)
        self.assertEqual(check_answer(**payload), result)
        self.assert_rejected("assignment_closed", self.check, pk=pk, value="1")

    def test_stale_draft_cannot_resurrect_wrong_answer_or_overwrite_correct_answer(self):
        pk = self.assign()
        open_assignment(actor=self.student.user, assignment_id=pk)
        self.check(pk, "9")
        self.assert_rejected("answer_conflict", save_draft, **self.target(pk), value="9")
        self.assertIsNone(Answer.objects.get().value)
        result = self.check(pk, "0,5", version=1)
        self.assert_rejected("answer_conflict", save_draft, **self.target(pk, version=1), value="9")
        self.assert_rejected("answer_closed", save_draft, **self.target(pk, version=result["version"]), value="9")
        self.assertEqual(Answer.objects.get().value, "0,5")

    def test_access_rechecked_before_returning_a_saved_result(self):
        pk = self.assign()
        other = self.make_student("other")
        for actor, reason in ((other.user, AccessReason.OBJECT_NOT_FOUND), (self.teacher, AccessReason.ROLE_DENIED)):
            with self.subTest(reason=reason):
                with self.assertRaises(AccessDenied) as denied:
                    open_assignment(actor=actor, assignment_id=pk)
                self.assertEqual(denied.exception.reason, reason)
                with self.assertRaises(AccessDenied) as denied:
                    check_answer(**(self.target(pk) | {"actor": actor}), value="1", request_id=uuid4())
                self.assertEqual(denied.exception.reason, reason)
        self.assertEqual(Assignment.objects.get(pk=pk).status, Assignment.Status.ISSUED)
        open_assignment(actor=self.student.user, assignment_id=pk)
        payload = self.target(pk) | {"value": "0,5", "request_id": uuid4()}
        check_answer(**payload)
        User.objects.filter(pk=self.student.user_id).update(must_change=True)
        with self.assertRaises(AccessDenied) as denied:
            check_answer(**payload)
        self.assertEqual(denied.exception.reason, AccessReason.PASSWORD_CHANGE_REQUIRED)
        User.objects.filter(pk=self.student.user_id).update(must_change=False)
        Assignment.objects.filter(pk=pk).update(student=other)
        with self.assertRaises(AccessDenied) as denied:
            check_answer(**payload)
        self.assertEqual(denied.exception.reason, AccessReason.OBJECT_NOT_FOUND)

    def test_previous_stage_cannot_be_edited_and_foreign_position_is_missing(self):
        pk = self.assign()
        open_assignment(actor=self.student.user, assignment_id=pk)
        with self.assertRaises(AccessDenied) as denied:
            save_draft(**self.target(pk, position=2), value="1")
        self.assertEqual(denied.exception.reason, AccessReason.OBJECT_NOT_FOUND)
        Stage.objects.create(assignment_id=pk, number=2)
        self.assert_rejected("stage_conflict", save_draft, **self.target(pk), value="1")
        self.assertEqual(Answer.objects.get().version, 0)

    def test_mixed_work_is_blocked_without_changes_even_for_supported_position(self):
        extended = create_task(**self.task_fields(EXTENDED_CARD))
        pk = self.assign(self.task, extended)
        self.assert_rejected("unsupported_assignment", open_assignment, actor=self.student.user, assignment_id=pk)
        self.assertEqual(Assignment.objects.get(pk=pk).status, Assignment.Status.ISSUED)
        Assignment.objects.filter(pk=pk).update(status=Assignment.Status.IN_PROGRESS)
        for call, extra in (
            (check_answer, {"value": "0,5", "request_id": uuid4()}),
            (save_draft, {"value": "0,5"}), (skip_answer, {}), (unskip_answer, {}),
        ):
            self.assert_rejected("unsupported_assignment", call, **self.target(pk), **extra)
        self.assertEqual(Assignment.objects.get(pk=pk).status, Assignment.Status.IN_PROGRESS)
        self.assertFalse(Answer.objects.filter(stage__assignment_id=pk).exclude(version=0).exists())
        self.assertFalse(Attempt.objects.exists())
        self.assertFalse(Operation.objects.filter(kind=Operation.Kind.CHECK_ANSWER).exists())

    def test_rollback_restores_draft_and_releases_request_id(self):
        pk = self.assign()
        open_assignment(actor=self.student.user, assignment_id=pk)
        draft = save_draft(**self.target(pk), value="8")
        payload = self.target(pk, version=draft["version"]) | {"value": "0,5", "request_id": uuid4()}
        with patch("work.student_services._mutation_result", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                check_answer(**payload)
        self.assertFalse(Attempt.objects.exists())
        self.assertFalse(Operation.objects.filter(kind=Operation.Kind.CHECK_ANSWER).exists())
        self.assertEqual(Answer.objects.values_list("value", "state", "version").get(), ("8", Answer.State.OPEN, 1))
        self.assertTrue(check_answer(**payload)["correct"])

    def test_attempt_constraints(self):
        pk = self.assign()
        open_assignment(actor=self.student.user, assignment_id=pk)
        self.check(pk, "7")
        attempt = Attempt.objects.get()
        other_operation = Operation.objects.create(
            actor=self.student.user, kind=Operation.Kind.CHECK_ANSWER, request_id=uuid4(), payload_hash="test",
        )
        for ordinal, operation in ((0, other_operation), (1, other_operation), (2, attempt.operation)):
            with self.subTest(ordinal=ordinal):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    Attempt.objects.create(
                        answer=attempt.answer, ordinal=ordinal, operation=operation, correct=False,
                    )

    def test_concurrent_checks_serialize_replays_and_conflict_with_other_requests(self):
        for same_request in (True, False):
            with self.subTest(same_request=same_request):
                pk = self.assign(limit=1)
                open_assignment(actor=self.student.user, assignment_id=pk)
                payload = self.target(pk) | {"value": "0,5", "request_id": uuid4()}
                other = payload if same_request else payload | {"request_id": uuid4()}
                worker_pid = Queue()

                def check_from_other_connection():
                    try:
                        with transaction.atomic(), connection.cursor() as cursor:
                            cursor.execute("SET LOCAL lock_timeout = '10s'")
                            cursor.execute("SELECT pg_backend_pid()")
                            worker_pid.put(cursor.fetchone()[0])
                            return check_answer(**other)
                    finally:
                        connection.close()

                with ThreadPoolExecutor(max_workers=1) as executor:
                    with transaction.atomic(), connection.cursor() as cursor:
                        first = check_answer(**payload)
                        future = executor.submit(check_from_other_connection)
                        pid = worker_pid.get(timeout=5)
                        deadline = monotonic() + 5
                        pause = Event()
                        while True:
                            cursor.execute("SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [pid])
                            if cursor.fetchone()[0]:
                                break
                            self.assertLess(monotonic(), deadline, "Не обнаружено ожидание блокировки.")
                            pause.wait(0.01)
                    if same_request:
                        self.assertEqual(future.result(timeout=10), first)
                    else:
                        self.assert_rejected("answer_conflict", future.result, timeout=10)
                self.assertEqual(Attempt.objects.filter(answer__stage__assignment_id=pk).count(), 1)
