"""Offline registration uses only throwaway inputs and does not import a model runtime."""

import hashlib
import json
import math
import struct
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from maintenance import sft_registry as registry


def put(path, data):
    path.write_text(json.dumps(data), encoding='utf8')
    return path


BASE = 'model.attn.q_proj.weight'
A = 'base_model.model.model.attn.q_proj.lora_A.weight'
B = 'base_model.model.model.attn.q_proj.lora_B.weight'


def weights(path, value=1.0, shapes=None):
    if shapes is None:
        shapes = {A: [4, 8], B: [12, 4]} if path.name.startswith('adapter') else {BASE: [12, 8]}
    write_tensors(
        path, {key: (shape, struct.pack('<f', value) * math.prod(shape)) for key, shape in shapes.items()}
    )


def write_tensors(path, tensors):
    meta = {}
    data = bytearray()
    for name, (shape, raw) in tensors.items():
        start = len(data)
        data.extend(raw)
        meta[name] = dict(dtype='F32', shape=shape, data_offsets=[start, len(data)])
    header = json.dumps(meta).encode()
    header += b' ' * (-len(header) % 8)
    path.write_bytes(struct.pack('<Q', len(header)) + header + data)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Registry(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.base, self.data, self.adapter, self.store = (
            self.root / k for k in ('base', 'data', 'adapter', 'store')
        )
        for folder in (self.base, self.data, self.adapter, self.store):
            folder.mkdir()
        put(self.base / 'config.json', dict(model_type='generated'))
        put(self.base / 'tokenizer.json', dict(version='1.0'))
        put(self.base / 'tokenizer_config.json', dict(chat_template='private-template'))
        weights(self.base / 'model.safetensors')
        for part in ('train', 'validation', 'test'):
            put(
                self.data / (part + '.jsonl'),
                dict(
                    group_id=part,
                    messages=[
                        dict(role='user', content='private-' + part),
                        dict(role='assistant', content='private-answer'),
                    ],
                ),
            )
        self.plan = dict(
            target_modules=['q_proj'],
            r=4,
            lora_alpha=8,
            lora_dropout=0.0,
            learning_rate=0.001,
            batch_size=2,
            seed=73,
            max_length=512,
            max_steps=20,
            gpu_mib=2048,
        )
        self.args = dict(base=self.base, data=self.data, plan=put(self.root / 'plan.json', self.plan))
        self.preview = registry.register(**self.args)
        self.rights = dict(
            purpose='sft', inputs=self.preview['inputs'], reference='private-approval', expires='2099-01-01'
        )
        self.approved = dict(self.args, grant=put(self.root / 'grant.json', self.rights), registry=self.store)

    def test_preview_pin_and_replay_without_model_loading(self):
        self.assertEqual(list(self.store.iterdir()), [])
        self.assertEqual(self.preview, registry.register(**self.args))
        result = registry.register(**self.approved)
        self.assertEqual(result, registry.register(**self.approved))
        path = self.store / (result['run'] + '.json')
        self.assertEqual(len(list(self.store.iterdir())), 1)
        self.assertEqual(json.loads(path.read_text('utf8'))['inputs'], self.preview['inputs'])
        for value in (self.preview, result, path.read_text('utf8')):
            self.assertNotIn('private-', str(value))
            self.assertNotIn(str(self.root), str(value))
        path.write_text('{}', encoding='utf8')
        with self.assertRaises(ValueError):
            registry.register(**self.approved)
        self.assertEqual(path.read_text('utf8'), '{}')

    def test_approval_is_bound_to_every_input_and_has_expiry(self):
        for change in (
            dict(purpose='api'),
            dict(expires='2000-01-01'),
            dict(reference=''),
            dict(inputs='0' * 64),
        ):
            put(self.approved['grant'], dict(self.rights, **change))
            with self.assertRaises(ValueError):
                registry.register(**self.approved)
        put(self.approved['grant'], self.rights)
        for path in (*self.data.iterdir(), *self.base.iterdir(), self.args['plan']):
            old = path.read_bytes()
            with self.subTest(path=path.name), self.assertRaises(ValueError):
                path.write_bytes(old + b' ')
                registry.register(**self.approved)
            path.write_bytes(old)
        self.assertFalse(list(self.store.iterdir()))

    def test_reject_unsupported_parameters_or_ambiguous_files(self):
        for change in (
            dict(r=True),
            dict(gpu_mib=-1),
            dict(learning_rate=float('nan')),
            dict(target_modules=['*']),
            dict(target_modules=['q', 'q']),
            dict(script='run'),
        ):
            put(self.args['plan'], dict(self.plan, **change))
            with self.assertRaises(ValueError):
                registry.register(**self.args)
        put(self.args['plan'], self.plan)
        for name in ('custom.py', 'pytorch_model.bin', 'model.safetensors.index.json'):
            extra = put(self.base / name, {})
            with self.assertRaises(ValueError):
                registry.register(**self.args)
            extra.unlink()

    def test_shards_are_pinned_and_index_cannot_name_other_paths(self):
        (self.base / 'model.safetensors').unlink()
        shards = ['model-00001-of-00002.safetensors', 'model-00002-of-00002.safetensors']
        weights(self.base / shards[0])
        weights(self.base / shards[1], shapes={'embed.weight': [16, 8]})
        index = self.base / 'model.safetensors.index.json'
        put(index, dict(weight_map={BASE: shards[0], 'embed.weight': shards[1]}))
        before = registry.register(**self.args)
        weights(self.base / shards[1], 2.0, shapes={'embed.weight': [16, 8]})
        self.assertNotEqual(before['inputs'], registry.register(**self.args)['inputs'])
        put(index, dict(weight_map={BASE: shards[1], 'embed.weight': shards[0]}))
        with self.assertRaises(ValueError):
            registry.register(**self.args)
        for value in ('../outside.safetensors', shards[0], 'model-00003-of-00003.safetensors'):
            put(index, dict(weight_map=dict(a=shards[0], b=value)))
            with self.assertRaises(ValueError):
                registry.register(**self.args)

    def test_invalid_weights_or_unknown_target_are_rejected_before_registration(self):
        path = self.base / 'model.safetensors'
        raw = path.read_bytes()
        for bad in (b'not a tensor archive', raw[:-1], raw + b'x', raw.replace(b'"F32"', b'"U64"')):
            path.write_bytes(bad)
            with self.assertRaises(ValueError):
                registry.register(**self.args)
        weights(path, shapes={'not_target.weight': [12, 8]})
        with self.assertRaises(ValueError):
            registry.register(**self.args)

    def test_read_only_recheck_never_replaces_missing_records(self):
        with self.assertRaises(ValueError):
            registry.register(**self.approved, existing_only=True)
        self.assertEqual(list(self.store.iterdir()), [])
        run = registry.register(**self.approved)
        self.assertEqual(run, registry.register(**self.approved, existing_only=True))
        request = self.adapter_files(run)
        with self.assertRaises(ValueError):
            registry.register(**request, existing_only=True)
        self.assertEqual(len(list(self.store.iterdir())), 1)
        registered = registry.register(**request)
        self.assertEqual(registered, registry.register(**request, existing_only=True))
        record = self.store / (registered['adapter'] + '.json')
        record.unlink()
        with self.assertRaises(ValueError):
            registry.register(**request, existing_only=True)
        self.assertFalse(record.exists())

    def adapter_files(self, result):
        weight = self.adapter / 'adapter_model.safetensors'
        weights(weight)
        config = {k: self.plan[k] for k in ('target_modules', 'r', 'lora_alpha', 'lora_dropout')}
        path = put(
            self.adapter / 'adapter_config.json', dict(config, peft_type='LORA', task_type='CAUSAL_LM')
        )
        receipt = dict(
            run=result['run'], weights=digest(weight), config=digest(path), image='a' * 64, steps=20
        )
        return dict(self.approved, adapter=self.adapter, receipt=put(self.root / 'receipt.json', receipt))

    def test_worker_receipt_cannot_rebind_an_adapter(self):
        result = registry.register(**self.approved)
        request = self.adapter_files(result)
        weight = self.adapter / 'adapter_model.safetensors'
        path = self.adapter / 'adapter_config.json'
        config = json.loads(path.read_text('utf8'))
        receipt = json.loads(request['receipt'].read_text('utf8'))
        bound = registry.register(**request)
        self.assertEqual(bound['run'], result['run'])
        self.assertEqual(bound, registry.register(**request))
        self.assertTrue((self.store / (bound['adapter'] + '.json')).exists())
        for change in (dict(run='f' * 64), dict(steps=21), dict(image='dev'), dict(config='f' * 64)):
            put(request['receipt'], dict(receipt, **change))
            with self.assertRaises(ValueError):
                registry.register(**request)
        for invalid in (
            {A: [4, 8]},
            {A: [4, 9], B: [12, 4]},
            {A: [2, 8], B: [12, 2]},
            {A: [4, 8], B: [13, 4]},
        ):
            weights(weight, shapes=invalid)
            put(request['receipt'], dict(receipt, weights=digest(weight)))
            with self.assertRaises(ValueError):
                registry.register(**request)
        put(request['receipt'], receipt)
        weights(weight, 3.0)
        with self.assertRaises(ValueError):
            registry.register(**request)
        put(path, dict(config, r=8))
        put(request['receipt'], dict(receipt, weights=digest(weight), config=digest(path)))
        with self.assertRaises(ValueError):
            registry.register(**request)
        self.assertEqual(len(list(self.store.iterdir())), 2)

    def test_parallel_registration_publishes_once_and_keeps_sources_read_only(self):
        for folder in (self.base, self.data):
            with self.assertRaises(ValueError):
                registry.register(**dict(self.approved, registry=folder))
        with ThreadPoolExecutor(max_workers=4) as pool:
            runs = list(pool.map(lambda _: registry.register(**self.approved)['run'], range(8)))
        self.assertEqual(len(set(runs)), 1)
        self.assertEqual([p.name for p in self.store.iterdir()], [runs[0] + '.json'])
        self.assertEqual(digest(self.store / (runs[0] + '.json')), runs[0])

    def test_cli_approval_failure_is_redacted(self):
        put(self.approved['grant'], dict(self.rights, purpose='invoke'))
        cmd = [sys.executable, '-m', 'maintenance.sft_registry']
        for k, v in self.approved.items():
            cmd.extend(['--' + k, str(v)])
        proc = subprocess.run(cmd, capture_output=True, timeout=20)
        self.assertEqual(proc.returncode, 2)
        self.assertFalse(proc.stdout)
        for text in (b'private-', b'Traceback', str(self.root).encode()):
            self.assertNotIn(text, proc.stderr)
        self.assertFalse(list(self.store.iterdir()))
