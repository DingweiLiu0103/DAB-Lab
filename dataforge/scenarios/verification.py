"""One explicit browser request solves one saved question without the answer key."""

from dataforge import storage as s
from dataforge.evaluation.grading import score
from dataforge.models import client

from . import questions, workshop


class StaleVerification(ValueError):
    """A new draft or connection cannot inherit earlier judgments."""


def context(body):
    try:
        doc = workshop.load(body)
    except ValueError as exc:
        raise StaleVerification(str(exc)) from None
    if not isinstance(body.get('model_id'), str):
        raise ValueError('请选择验题模型')
    model = s.get('models', body['model_id'], missing_ok=True)
    if (
        not model
        or any(body.get(k) != model.get(k) for k in ('model', 'base_url'))
        or ('snapshot_id' in body and body['snapshot_id'] != s.digest(model))
    ):
        raise StaleVerification('模型连接已变更，请刷新后重新核对')
    return doc, model


def verify(body):
    doc, model = context(body)
    if doc['kind'] != 'text':
        raise ValueError('表格题请使用本地 SQL 校验')
    task = next((t for t in doc['tasks'] if t['id'] == body.get('task_id')), None)
    if not task:
        raise ValueError('请选择题目和验题模型')
    manifest = {'system_prompt': questions.TEXT_SYSTEM, 'answer_formats': questions.FORMATS}
    reply, usage = client.api_call(
        model, questions.messages(task, manifest), temperature=0, max_tokens=8192, timeout=120
    )
    context(dict(body, snapshot_id=s.digest(model)))  # Also reject edits during the request.
    if usage.get('finish_reason') in ('length', 'max_tokens'):
        return {'status': 'incomplete', 'note': '输出截断'}
    try:
        answer = questions.parse_answer(reply.get('content'), task['validator'])
    except ValueError:
        return {'status': 'incomplete', 'note': '没有最终答案'}
    if score(answer, task):
        return {'status': 'match'}
    if questions.invalid_format(answer, task['validator']):
        return {'status': 'incomplete', 'note': '输出格式不符'}
    return {'status': 'conflict', 'answer': answer}
