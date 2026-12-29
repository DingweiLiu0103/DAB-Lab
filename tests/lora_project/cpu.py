"""Synthetic CPU experiment only. Generates its own small causal base and tokenization."""

import hashlib
import json
import tempfile
import time
from pathlib import Path

import torch
from torch import nn
from torch.nn import functional as F

from maintenance.sft_data import PARTS, inspect

ROLES = {'system': 256, 'user': 257, 'assistant': 258}
END = 259
WIDTH = 32
CONFIG = dict(
    rank=4,
    alpha=8,
    target='head',
    length=96,
    seed=73,
    steps=60,
    lr=0.04,
    template='role-byte-end-v1',
    tokenizer='utf8-v1',
    dropout=0.0,
)
IGNORE = -100


def encode(messages):
    ids, labels = [], []
    for message in messages:
        role = message['role']
        content = [*message['content'].encode(), END]
        ids.extend([ROLES[role], *content])
        labels.append(IGNORE)
        labels.extend(content if role == 'assistant' else [IGNORE] * len(content))
    if len(ids) > CONFIG['length']:
        raise ValueError('对话超过微型模型上限，不截断训练目标。')
    return ids, labels


class Tiny(nn.Module):
    def __init__(self):
        super().__init__()
        self.embed = nn.Embedding(END + 1, WIDTH)
        self.pos = nn.Embedding(CONFIG['length'], WIDTH)
        self.context = nn.TransformerEncoderLayer(WIDTH, 4, 64, dropout=0.0, batch_first=True)
        self.head = nn.Linear(WIDTH, END + 1, bias=False)
        self.requires_grad_(False)
        self.left = nn.Parameter(torch.randn(WIDTH, CONFIG['rank']) * 0.02)
        self.right = nn.Parameter(torch.zeros(CONFIG['rank'], END + 1))

    def forward(self, ids, adapted=True):
        n = ids.shape[1]
        mask = torch.ones(n, n, dtype=torch.bool).triu(1)
        hidden = self.context(self.embed(ids) + self.pos(torch.arange(n)), src_mask=mask)
        output = self.head(hidden)
        if adapted:
            output = output + (hidden @ self.left @ self.right) * (CONFIG['alpha'] / CONFIG['rank'])
        return output


def make(seed=CONFIG['seed']):
    with torch.random.fork_rng(devices=[]):
        torch.random.default_generator.manual_seed(seed)
        return Tiny().eval()


def digest(model, adapter=False):
    h = hashlib.sha256()
    for key, value in model.named_parameters():
        if (key in ('left', 'right')) == adapter:
            h.update(key.encode() + value.detach().contiguous().numpy().tobytes())
    return h.hexdigest()


def save(path, model, proof):
    payload = dict(
        config=CONFIG,
        base=digest(model),
        adapter=digest(model, True),
        data=proof,
        left=model.left.tolist(),
        right=model.right.tolist(),
    )
    with path.open('x', encoding='utf8') as stream:
        json.dump(payload, stream, allow_nan=False)


def load(path, model, *, proof, expected_adapter, template=CONFIG['template']):
    # Only the two known numeric tensors from our own disposable run, never a pickled object.
    data = json.loads(path.read_text(encoding='utf8'))
    if data['base'] != digest(model) or data['config'] != CONFIG or template != CONFIG['template']:
        raise ValueError('基座、配置或模板不匹配。')
    if data['data'] != proof:
        raise ValueError('对话分区已变更。')
    weights = [torch.tensor(data[k], dtype=torch.float32) for k in ('left', 'right')]
    if any(
        x.shape != y.shape or not torch.isfinite(x).all()
        for x, y in zip(weights, (model.left, model.right), strict=True)
    ):
        raise ValueError('适配器形状或数值无效。')
    h = hashlib.sha256()
    for name, value in zip(('left', 'right'), weights, strict=True):
        h.update(name.encode() + value.numpy().tobytes())
    if data['adapter'] != h.hexdigest() or data['adapter'] != expected_adapter:
        raise ValueError('适配器摘要不符。')
    with torch.no_grad():
        model.left.copy_(weights[0])
        model.right.copy_(weights[1])


def partitions(root):
    return inspect([root / (part + '.jsonl') for part in PARTS])


def synthetic(root):
    for part, count in zip(PARTS, (16, 4, 4), strict=True):
        path = root / (part + '.jsonl')
        with path.open('x', encoding='utf8') as out:
            for i in range(count):
                label = 'AB'[i % 2]
                prefix = {'train': 'T', 'validation': 'V', 'test': 'H'}[part]
                messages = [
                    dict(role='user', content=f'{prefix}{i:02} zone {label}'),
                    dict(role='assistant', content=label),
                ]
                print(json.dumps(dict(group_id=prefix + str(i), messages=messages)), file=out)
    return partitions(root)


@torch.no_grad()
def evaluate(model, examples, adapted):
    # Only the prompt and the assistant role marker enter generation.
    scores = []
    started = time.perf_counter()
    for row in examples:
        prefix = encode(row[:-1])[0] + [ROLES['assistant']]
        generated = []
        for _ in range(2):
            logits = model(torch.tensor([prefix + generated]), adapted)
            generated.append(int(logits[0, -1].argmax()))
            if generated[-1] == END:
                break
        scores.append(generated == [*row[-1]['content'].encode(), END])
    return dict(
        samples=len(scores),
        passed=sum(scores),
        latency_ms=(time.perf_counter() - started) * 1000 / len(scores),
        device='cpu',
        gpu_bytes=None,
        cost=None,
    ), scores


def fit(model, train, stop):
    batches = [encode(row) for row in train]
    ids, labels = (torch.tensor(items) for items in zip(*batches, strict=True))
    opt = torch.optim.Adam([model.left, model.right], lr=CONFIG['lr'])
    losses = []
    for step in range(CONFIG['steps']):
        if stop(step):
            raise InterruptedError('已取消')
        opt.zero_grad(set_to_none=True)
        logits = model(ids[:, :-1])
        loss = F.cross_entropy(logits.transpose(1, 2), labels[:, 1:], ignore_index=IGNORE)
        loss.backward()
        opt.step()
        losses.append(loss.item())
    return ids, losses


def rehearse(root, *, stop=lambda step: False):
    rows, proof = synthetic(root)
    model = make()
    base, initial = digest(model), digest(model, True)
    ids, losses = fit(model, rows['train'], stop)
    validation, _ = evaluate(model, rows['validation'], True)
    if stop(CONFIG['steps']):
        raise InterruptedError('已取消')
    path = root / 'adapter.json'
    expected_adapter = digest(model, True)
    save(path, model, proof)
    loaded = make()
    current, checked = partitions(root)
    load(path, loaded, proof=checked, expected_adapter=expected_adapter)
    with torch.no_grad():
        reload_ok = torch.allclose(model(ids), loaded(ids), rtol=1e-6, atol=1e-6)
        rollback = torch.equal(loaded(ids, False), make()(ids, False))
    before, a = evaluate(loaded, current['test'], False)
    after, b = evaluate(loaded, current['test'], True)
    for result in (before, after):
        result['test_sha256'] = proof['test']['sha256']
    return dict(
        frozen=base == digest(model),
        updated=initial != digest(model, True),
        reloaded=reload_ok,
        rollback=rollback,
        first_loss=losses[0],
        last_loss=losses[-1],
        base=before,
        adapted=after,
        validation=validation,
        trials=[dict(id=i, baseline=x, candidate=y) for i, (x, y) in enumerate(zip(a, b, strict=True), 1)],
        config=CONFIG,
        torch_version=str(torch.__version__),
        data=proof,
        base_sha256=base,
        adapter_sha256=digest(loaded, True),
    )


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(rehearse(Path(tmp)), indent=2))
