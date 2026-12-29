"""Offline LoRA training, comparison and short-lived inference in the dedicated image."""

import argparse
import math
import os
import random
import signal
import sys
import tempfile
import time
from pathlib import Path

from maintenance import sft_data
from maintenance import sft_registry as registry

BASE = Path('/base')
INPUT = Path('/input')
OUT = Path('/out')
IGNORE = -100
GENERATE = 32


def require(ok):
    if not ok:
        raise ValueError('作业输入或运行环境未通过核对。')


def pinned(name, digest):
    raw = registry._read(INPUT / name)
    require(registry._sha(raw) == digest)
    return registry._json(raw)


def verify(args):
    require(registry.HASH.fullmatch(args.image) and registry.HASH.fullmatch(args.run))
    parts = () if args.serve else ('test',) if args.adapter else ('train', 'validation')
    names = {'run.json', 'grant.json', 'plan.json', *(p + '.jsonl' for p in parts)}
    if args.adapter:
        names.update(('adapter', 'adapter.json', 'receipt.json'))
    require(registry._names(INPUT) == names)
    run = pinned('run.json', args.run)
    files, tensors = registry._base(BASE)
    raw = registry._read(INPUT / 'plan.json')
    plan = registry._plan(raw)
    rows, splits = sft_data.read_splits((k, INPUT / (k + '.jsonl')) for k in parts) if parts else ({}, {})
    require(all(run['data'][k] == splits[k] for k in parts))
    snapshot = dict(schema=1, base=files, data=run['data'], plan=plan, plan_sha256=registry._sha(raw))
    inputs = registry._sha(registry._encode(snapshot))
    grant = registry._authorize(INPUT / 'grant.json', inputs)
    require(run == dict(snapshot, inputs=inputs, approval=grant, kind='sft'))
    expected = registry._expected(tensors, plan)
    if args.adapter:
        binding = registry._binding(INPUT / 'adapter', INPUT / 'receipt.json', args.run, plan, expected)
        require(binding == pinned('adapter.json', args.adapter) and binding['image'] == args.image)
    return plan, rows, expected, splits


def encode(tok, messages, limit):
    """Reject non-prefix templates rather than learning the system or user text."""

    def render(turns, prompt):
        return tok.apply_chat_template(turns, tokenize=True, add_generation_prompt=prompt)

    ids = render(messages, False)
    require(1 < len(ids) <= limit)
    labels = [IGNORE] * len(ids)
    last = 0
    for i, msg in enumerate(messages):
        if msg['role'] != 'assistant':
            continue
        prefix = render(messages[:i], True)
        # A template that ignores the generation flag would train the assistant role marker.
        require(prefix != render(messages[:i], False))
        complete = ids if i == len(messages) - 1 else render(messages[: i + 1], False)
        require(
            last < len(prefix) < len(complete)
            and ids[: len(complete)] == complete
            and complete[: len(prefix)] == prefix
        )
        answer = complete[len(prefix) :]
        require(any(t not in tok.all_special_ids for t in answer) and tok.unk_token_id not in answer)
        labels[len(prefix) : len(complete)] = answer
        last = len(complete)
    return ids, labels, prefix, answer


def _stats(samples):
    return dict(
        samples=len(samples),
        supervised_tokens=sum(t != IGNORE for _, labels, _, _ in samples for t in labels),
        max_tokens=max(len(x[0]) for x in samples),
    )


def _device(plan):
    import torch

    budget = plan['gpu_mib']
    if not budget:
        return 'cpu'
    if not torch.cuda.is_available() or torch.cuda.device_count() != 1:
        raise ValueError('需要单个可见的 CUDA 设备。')
    total = torch.cuda.get_device_properties(0).total_memory
    require(budget * 1024**2 <= total)
    torch.cuda.set_per_process_memory_fraction(budget * 1024**2 / total, 0)
    return 'cuda'


def _peak(device):
    if device == 'cuda':
        import torch

        return torch.cuda.max_memory_allocated(0)
    return None


def _load(plan, device):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    options = dict(local_files_only=True, trust_remote_code=False)
    config = registry._json(registry._read(BASE / 'config.json', 4 * 1024**2))
    require(config['model_type'] in ('llama', 'qwen2') and not config.get('quantization_config'))
    require(plan['max_length'] <= config['max_position_embeddings'])
    tok = AutoTokenizer.from_pretrained(str(BASE), use_fast=True, **options)
    require(tok.is_fast and tok.eos_token_id is not None and isinstance(tok.chat_template, str))
    model, info = AutoModelForCausalLM.from_pretrained(
        str(BASE), use_safetensors=True, output_loading_info=True, dtype=torch.float32, **options
    )
    require(
        not any(info.get(k) for k in ('missing_keys', 'unexpected_keys', 'mismatched_keys', 'error_msgs'))
    )
    require(len(tok) <= model.config.vocab_size)
    model.requires_grad_(False)
    return tok, model.to(device).eval()


def _batch(samples, pad, device):
    import torch

    length = max(len(x[0]) for x in samples)

    def matrix(index, fill):
        return torch.tensor(
            [row[index] + [fill] * (length - len(row[index])) for row in samples], device=device
        )

    return dict(
        input_ids=matrix(0, pad),
        labels=matrix(1, IGNORE),
        attention_mask=torch.tensor(
            [[1] * len(x[0]) + [0] * (length - len(x[0])) for x in samples], device=device
        ),
    )


def _logits(model, probe):
    import torch

    with torch.no_grad():
        return model.eval()(input_ids=probe, use_cache=False).logits.detach().cpu()


def _train(model, tok, examples, plan, device, folder, args, expected):
    import torch
    from peft import LoraConfig, PeftModel, get_peft_model

    train = examples['train']
    validation = examples['validation']
    pad = tok.pad_token_id if tok.pad_token_id is not None else tok.eos_token_id
    probe = torch.tensor([validation[0][2]], device=device)
    baseline = _logits(model, probe)
    frozen = [(p, p._version) for p in model.parameters()]
    settings = LoraConfig(task_type='CAUSAL_LM', bias='none', **{k: plan[k] for k in registry.LORA})
    adapted = get_peft_model(model, settings)
    trainable = {name: p for name, p in adapted.named_parameters() if p.requires_grad}
    require(trainable and all('.lora_A.' in k or '.lora_B.' in k for k in trainable))
    optim = torch.optim.AdamW(trainable.values(), lr=plan['learning_rate'], weight_decay=0.0)
    rng = random.Random(plan['seed'])
    order = list(range(len(train)))
    size = plan['batch_size']
    first_loss = None
    adapted.train()
    offset = len(order)
    for step in range(plan['max_steps']):
        if offset >= len(order):
            rng.shuffle(order)
            offset = 0
        batch = [train[i] for i in order[offset : offset + size]]
        offset += size
        optim.zero_grad(set_to_none=True)
        loss = adapted(**_batch(batch, pad, device), use_cache=False).loss
        require(torch.isfinite(loss).item())
        loss.backward()
        torch.nn.utils.clip_grad_norm_(trainable.values(), 1.0, error_if_nonfinite=True)
        optim.step()
        if not step:
            first_loss = loss.item()
            print('training-started', flush=True)
    require(all(not p.requires_grad and p._version == v for p, v in frozen))
    require(all(torch.isfinite(p).all().item() for p in trainable.values()))
    require(any(torch.count_nonzero(p).item() for name, p in trainable.items() if '.lora_B.' in name))
    del optim, trainable
    reference = _logits(adapted, probe)
    require(not torch.equal(baseline, reference))
    total = 0
    with torch.no_grad():
        for i in range(0, len(validation), size):
            chunk = validation[i : i + size]
            value = adapted(**_batch(chunk, pad, device), use_cache=False).loss.item()
            require(math.isfinite(value))
            total += value * _stats(chunk)['supervised_tokens']
    target = folder / 'adapter'
    adapted.save_pretrained(target, safe_serialization=True, save_embedding_layers=False)
    (target / 'README.md').unlink(missing_ok=True)
    weights = target / 'adapter_model.safetensors'
    config = target / 'adapter_config.json'
    receipt = dict(
        run=args.run,
        image=args.image,
        steps=plan['max_steps'],
        weights=registry._weight(weights)[0],
        config=registry._sha(registry._read(config)),
    )
    receipt_path = folder / 'receipt.json'
    receipt_path.write_bytes(registry._encode(receipt))
    registry._binding(target, receipt_path, args.run, plan, expected)
    base = adapted.unload()
    require(torch.equal(baseline, _logits(base, probe)))
    loaded = PeftModel.from_pretrained(base, str(target), is_trainable=False, local_files_only=True)
    torch.testing.assert_close(reference, _logits(loaded, probe), rtol=1e-5, atol=1e-6)
    with loaded.disable_adapter():
        require(torch.equal(baseline, _logits(loaded, probe)))
    return dict(
        steps=plan['max_steps'],
        first_loss=first_loss,
        last_loss=loss.item(),
        frozen=True,
        updated=True,
        reloaded=True,
        rollback=True,
        train=_stats(train),
        validation=dict(_stats(validation), loss=total / _stats(validation)['supervised_tokens']),
    )


def _generation(tok):
    from transformers import GenerationConfig

    return GenerationConfig(
        do_sample=False,
        num_beams=1,
        max_new_tokens=GENERATE,
        pad_token_id=tok.eos_token_id,
        eos_token_id=tok.eos_token_id,
    )


def prompt(tok, request, limit):
    require(set(request) == {'role', 'message'} and request['role'] in ('base', 'adapted'))
    text = request['message']
    require(isinstance(text, str) and text.strip() and len(text.encode('utf8')) <= 4096)
    turns = [dict(role='user', content=text)]
    ids = tok.apply_chat_template(turns, tokenize=True, add_generation_prompt=True)
    require(ids != tok.apply_chat_template(turns, tokenize=True, add_generation_prompt=False))
    require(0 < len(ids) <= limit - GENERATE)
    return ids


def _serve(model, tok, plan):
    from contextlib import nullcontext

    import torch
    from peft import PeftModel

    probe = torch.tensor([[tok.eos_token_id]])
    baseline = _logits(model, probe)
    loaded = PeftModel.from_pretrained(
        model, str(INPUT / 'adapter'), is_trainable=False, local_files_only=True
    ).eval()
    with loaded.disable_adapter():
        require(torch.equal(_logits(loaded, probe), baseline))
    policy = _generation(tok)
    print('{"status":"ready"}', flush=True)
    while raw := sys.stdin.buffer.readline(32769):
        require(len(raw) <= 32768 and raw.endswith(b'\n'))
        request = registry._json(raw)
        ids = prompt(tok, request, plan['max_length'])
        x = torch.tensor([ids])
        role = request['role']
        with torch.no_grad(), loaded.disable_adapter() if role == 'base' else nullcontext():
            output = loaded.generate(input_ids=x, attention_mask=torch.ones_like(x), generation_config=policy)
        tokens = output[0, len(ids) :].tolist()
        result = dict(role=role, text=tok.decode(tokens, skip_special_tokens=True), tokens=len(tokens))
        print(registry._encode(result).decode('ascii'), flush=True)


def _compare(model, tok, samples, plan, device):
    import torch
    from peft import PeftModel

    policy = _generation(tok)
    result = dict(
        decoding='greedy', max_new_tokens=GENERATE, trials=[dict(id=i + 1) for i in range(len(samples))]
    )
    for role in ('base', 'adapted'):
        if device == 'cuda':
            torch.cuda.reset_peak_memory_stats(0)
        # Measure the original model before allocating any adapter tensors.
        if role == 'adapted':
            model = PeftModel.from_pretrained(
                model, str(INPUT / 'adapter'), is_trainable=False, local_files_only=True
            ).eval()
        with torch.no_grad():
            for row, (_, _, prefix, answer) in zip(result['trials'], samples, strict=True):
                require(len(prefix) + GENERATE <= plan['max_length'] and len(answer) <= GENERATE)
                require(answer[-1] == tok.eos_token_id and tok.eos_token_id not in answer[:-1])
                x = torch.tensor([prefix], device=device)
                if device == 'cuda':
                    torch.cuda.synchronize()
                started = time.perf_counter()
                output = model.generate(
                    input_ids=x, attention_mask=torch.ones_like(x), generation_config=policy
                )
                generated = output[0, len(prefix) :].tolist()
                row[role + '_ms'] = (time.perf_counter() - started) * 1000
                row[role] = generated == answer
                del output, x
        result[role] = dict(
            samples=len(samples),
            passed=sum(row[role] for row in result['trials']),
            latency_ms=sum(row[role + '_ms'] for row in result['trials']) / len(samples),
            gpu_bytes=_peak(device),
            cost=None,
        )
    return result


def execute(args):
    require(os.geteuid() != 0)
    if args.serve:
        require(args.adapter and not OUT.exists())
    else:
        require(not list(OUT.iterdir()))
    require(args.adapter is None or registry.HASH.fullmatch(args.adapter))
    require(os.environ.get('HF_HUB_OFFLINE') == '1')
    plan, rows, expected, splits = verify(args)
    from importlib.metadata import version

    import torch

    device = _device(plan)
    torch.manual_seed(plan['seed'])
    tok, model = _load(plan, device)
    if args.serve:
        require(device == 'cpu')
        return _serve(model, tok, plan)
    examples = {k: [encode(tok, row, plan['max_length']) for row in group] for k, group in rows.items()}
    started = time.perf_counter()
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        folder = Path(tmp)
        if args.adapter:
            result = _compare(model, tok, examples['test'], plan, device)
            result.update(adapter=args.adapter, test_sha256=splits['test']['sha256'])
            filename = 'comparison.json'
        else:
            result = _train(model, tok, examples, plan, device, folder, args, expected)
            filename = 'training.json'
        peak = _peak(device)
        if args.adapter and peak is not None:
            peak = max(peak, result['base']['gpu_bytes'])
        require(peak is None or peak <= plan['gpu_mib'] * 1024**2)
        result.update(
            run=args.run,
            image=args.image,
            device=device,
            gpu_bytes=peak,
            cost=None,
            seconds=time.perf_counter() - started,
            versions={k: version(k) for k in ('torch', 'peft', 'transformers', 'safetensors')},
        )
        (folder / filename).write_bytes(registry._encode(result))
        # Check that approval and inputs remain pinned before making the snapshot visible.
        verify(args)
        folder.rename(OUT / 'result')


def interrupt(*_):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description='运行一次已登记的 LoRA 训练或独立对比。')
    parser.add_argument('--run', required=True)
    parser.add_argument('--image', required=True)
    parser.add_argument('--adapter')
    parser.add_argument('--serve', action='store_true')
    args = parser.parse_args()
    signal.signal(signal.SIGTERM, interrupt)
    try:
        execute(args)
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        # Never forward library exceptions that may contain local paths or tokens.
        print('SFT job rejected:', type(error).__name__, file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
