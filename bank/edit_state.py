import json
from hashlib import sha256

from django.core.signing import BadSignature, Signer


class TaskEditConflict(Exception):
    """The submitted form does not match the current card."""


class TemplateEditConflict(Exception):
    """The submitted form does not match the current template."""


def _state_digest(state):
    return sha256(json.dumps(state, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _fingerprint(task):
    links = list(task.asset_links.order_by("slot").values_list("slot", "asset_id"))
    state = [
        task.pk, task.owner_id, task.topic_id, task.grade, task.kind, task.source,
        task.difficulty, task.max_points, task.content, task.key, links,
    ]
    return _state_digest(state)


def task_edit_token(task):
    return Signer(salt="bank.task-edit.v1").sign(_fingerprint(task))


def require_task_edit_token(task, token):
    try:
        original = Signer(salt="bank.task-edit.v1").unsign(token or "")
    except BadSignature:
        raise TaskEditConflict from None
    if original != _fingerprint(task):
        raise TaskEditConflict


def template_edit_token(fields, items):
    return Signer(salt="bank.template-edit.v1").sign(_state_digest([fields, items]))


def require_template_edit_token(fields, items, token):
    signer = Signer(salt="bank.template-edit.v1")
    try:
        original = signer.unsign(token) if isinstance(token, str) else None
    except BadSignature:
        raise TemplateEditConflict from None
    if original != _state_digest([fields, items]):
        raise TemplateEditConflict
