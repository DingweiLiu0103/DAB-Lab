"""CPU-only rehearsal on a generated miniature model. No checkpoints or datasets from outside."""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(importlib.util.find_spec('torch'), 'trainer')
class Adapter(unittest.TestCase):
    def setUp(self):
        from tests.lora_project import cpu

        self.cpu = cpu
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_only_assistant_targets_and_no_truncated_label(self):
        messages = [
            dict(role='system', content='rules'),
            dict(role='user', content='订单'),
            dict(role='assistant', content='A'),
        ]
        _, labels = self.cpu.encode(messages)
        self.assertEqual([v for v in labels if v != -100], [ord('A'), self.cpu.END])
        with self.assertRaises(ValueError):
            self.cpu.encode([messages[1], dict(role='assistant', content='x' * 200)])

    def test_frozen_base_reload_holdout_and_rollback(self):
        result = self.cpu.rehearse(self.root)
        self.assertTrue(result['frozen'])
        self.assertTrue(result['updated'])
        self.assertTrue(result['reloaded'])
        self.assertTrue(result['rollback'])
        self.assertLess(result['last_loss'], result['first_loss'])
        self.assertEqual(result['validation']['samples'], 4)
        self.assertEqual(result['base']['samples'], 4)
        self.assertEqual(result['adapted']['samples'], 4)
        self.assertEqual(result['base']['test_sha256'], result['adapted']['test_sha256'])
        self.assertEqual(len(result['trials']), 4)
        self.assertNotIn('messages', str(result))
        kwargs = dict(proof=result['data'], expected_adapter=result['adapter_sha256'])
        with self.assertRaises(ValueError):
            self.cpu.load(self.root / 'adapter.json', self.cpu.make(seed=99), **kwargs)
        with self.assertRaises(ValueError):
            self.cpu.load(self.root / 'adapter.json', self.cpu.make(), template='other', **kwargs)
        raw = (self.root / 'adapter.json').read_text()
        (self.root / 'adapter.json').write_text(raw.replace('"rank": 4', '"rank": 5'))
        with self.assertRaises(ValueError):
            self.cpu.load(self.root / 'adapter.json', self.cpu.make(), **kwargs)

    def test_reload_rechecks_all_partitions_and_external_adapter_identity(self):
        result = self.cpu.rehearse(self.root)
        path = self.root / 'adapter.json'
        model = self.cpu.make()
        original = self.cpu.digest(model, True)
        kwargs = dict(proof=result['data'], expected_adapter=result['adapter_sha256'])
        for part in self.cpu.PARTS:
            changed = self.root / (part + '.jsonl')
            content = changed.read_bytes()
            changed.write_bytes(content.replace(b'zone ', b'sector '))
            with self.assertRaisesRegex(ValueError, '分区'):
                self.cpu.load(
                    path,
                    model,
                    proof=self.cpu.partitions(self.root)[1],
                    expected_adapter=result['adapter_sha256'],
                )
            self.assertEqual(self.cpu.digest(model, True), original)
            changed.write_bytes(content)
        payload = json.loads(path.read_text(encoding='utf8'))
        payload.update(left=model.left.tolist(), right=model.right.tolist(), adapter=original)
        path.write_text(json.dumps(payload), encoding='utf8')
        with self.assertRaisesRegex(ValueError, '适配器'):
            self.cpu.load(path, model, **kwargs)

    def test_register_trained_matrices_against_pinned_base(self):
        from maintenance import sft_registry
        from tests.test_sft_registry import digest, put, write_tensors

        cpu = self.cpu
        base, data, store, out = (self.root / k for k in ('base', 'splits', 'store', 'adapter'))
        for folder in (base, data, store, out):
            folder.mkdir()
        examples, proof = cpu.synthetic(data)
        model = cpu.make()
        cfg = cpu.CONFIG
        put(base / 'config.json', dict(model_type='synthetic', width=cpu.WIDTH))
        put(base / 'tokenizer.json', dict(type=cfg['tokenizer']))
        put(base / 'tokenizer_config.json', dict(chat_template=cfg['template']))

        def tensor(x):
            return list(x.shape), x.detach().contiguous().numpy().tobytes()

        write_tensors(
            base / 'model.safetensors',
            {k: tensor(v) for k, v in model.named_parameters() if not v.requires_grad},
        )
        lora = dict(
            target_modules=[cfg['target']],
            r=cfg['rank'],
            lora_alpha=cfg['alpha'],
            lora_dropout=cfg['dropout'],
        )
        plan = dict(
            lora,
            max_steps=cfg['steps'],
            seed=cfg['seed'],
            batch_size=len(examples['train']),
            learning_rate=cfg['lr'],
            max_length=cfg['length'],
            gpu_mib=0,
        )
        args = dict(base=base, data=data, plan=put(self.root / 'plan.json', plan))
        inputs = sft_registry.register(**args)
        self.assertEqual(inputs['data'], proof)
        grant = dict(purpose='sft', inputs=inputs['inputs'], expires='2099-01-01', reference='fixture')
        args.update(grant=put(self.root / 'grant.json', grant), registry=store)
        run = sft_registry.register(**args)['run']
        before = cpu.digest(model, True)
        _, losses = cpu.fit(model, examples['train'], lambda _: False)
        self.assertNotEqual(before, cpu.digest(model, True))
        conf = put(out / 'adapter_config.json', dict(lora, peft_type='LORA', task_type='CAUSAL_LM'))
        weight = out / 'adapter_model.safetensors'
        write_tensors(
            weight,
            {
                'base_model.model.head.lora_A.weight': tensor(model.left.T),
                'base_model.model.head.lora_B.weight': tensor(model.right.T),
            },
        )
        # A fixture digest stands in for an independent image in this host-only run.
        receipt = dict(
            run=run, steps=len(losses), image='a' * 64, config=digest(conf), weights=digest(weight)
        )
        args.update(adapter=out, receipt=put(self.root / 'receipt.json', receipt))
        bound = sft_registry.register(**args)
        self.assertEqual(bound['run'], run)
        saved = json.loads((store / (bound['adapter'] + '.json')).read_text('utf8'))
        self.assertEqual(saved['weights'], digest(weight))
        self.assertEqual(saved['steps'], cfg['steps'])
        self.assertEqual(saved['run'], run)

    def test_cancel_does_not_publish_partial_adapter(self):
        with self.assertRaises(InterruptedError):
            self.cpu.rehearse(self.root, stop=lambda step: step >= 2)
        self.assertFalse((self.root / 'adapter.json').exists())
