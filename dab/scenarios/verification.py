"""One explicit browser request solves one saved question without the answer key."""

from dab import storage as s
from dab.evaluation.grading import score
from dab.models import client

from . import questions, workshop


def verify(body):
    doc = workshop.load(body)
    if doc['kind'] != 'text':
        raise ValueError('表格题请使用本地 SQL 校验')
    task = next((t for t in doc['tasks'] if t['id'] == body.get('task_id')), None)
    if not task or not isinstance(body.get('model_id'), str):
        raise ValueError('请选择题目和验题模型')
    model = s.get('models', body['model_id'])
    if any(body.get(k) != model.get(k) for k in ('model', 'base_url')):
        raise ValueError('模型连接已变更，请刷新后重新核对')
    manifest = {'system_prompt': questions.TEXT_SYSTEM, 'answer_formats': questions.FORMATS}
    reply, usage = client.api_call(
        model, questions.messages(task, manifest), temperature=0, max_tokens=8192, timeout=120
    )
    workshop.load(body)  # Reject edits made while the model was answering.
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
