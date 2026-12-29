"""Run inside the isolated GPU trainer created by training_smoke.cjs."""

import numpy as np
import torch

from dataforge.training.catalog import CATALOG
from dataforge.training.data import prepare
from dataforge.training.inference import predict, restore
from dataforge.training.queue import validate
from dataforge.training.run import train


def check_algorithm(name, spec):
    config, data = validate(
        dict(name=name, algorithm=name, source='sample', epochs=1, lr=spec['lr'], device='cuda')
    )
    torch.cuda.reset_peak_memory_stats()
    initial = torch.cuda.memory_allocated()
    raw, validation = train(config, data, lambda _: None)
    torch.cuda.synchronize()
    peak = torch.cuda.max_memory_allocated()
    assert peak > initial, f'{name} did not allocate CUDA memory'
    checkpoint, fitted = restore(raw)
    assert checkpoint['validation'] == validation and checkpoint['config'] == config, name
    assert all(p.device.type == 'cpu' for p in fitted.parameters()), name
    x, _, _, valid, meta = prepare(config, data)
    pred = predict(fitted, spec, meta, x[valid], reconstruct=True)
    assert len(pred) == len(valid) and np.isfinite(pred).all(), name
    return peak


if __name__ == '__main__':
    peaks = [check_algorithm(key, spec) for key, spec in CATALOG.items() if spec['engine'] == 'torch']
    print(f'PASS CUDA training and CPU reload for {len(peaks)} recipes, peak allocated {max(peaks)} bytes')
