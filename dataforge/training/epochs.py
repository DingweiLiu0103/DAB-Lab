"""Epoch-boundary state for opt-in supervised torch runs. No serialized input from clients."""

import hashlib
import io
import json
import math

import torch


@torch.no_grad()
def monitor_loss(net, x, targets, rows, criterion):
    net.eval()
    predictions = torch.cat([net(x[batch]) for batch in rows.split(64)])
    return float(criterion(predictions, targets[rows]).item())


class Control:
    def __init__(self, config, meta, net, optimizer, checkpoint, save):
        self.net, self.optimizer, self.save = net, optimizer, save
        self.cuda = config['device'] == 'cuda'
        self.settings = config['control']
        self.limit = config['epochs']
        self.rows = torch.tensor(meta['_monitor'], device=config['device'])
        # Include the recipe, fitted preprocessing, input and both split fingerprints.
        recipe = {key: value for key, value in config.items() if key != 'resume_from'}
        binding = [1, str(torch.__version__), recipe, meta]
        self.key = hashlib.sha256(json.dumps(binding, sort_keys=True, allow_nan=False).encode()).hexdigest()
        self.scheduler = torch.optim.lr_scheduler.StepLR(optimizer, self.settings['step'], gamma=0.5)
        self.history = []
        self.best_epoch = 0
        self.best = None
        if checkpoint is not None:
            state = torch.load(io.BytesIO(checkpoint), map_location='cpu', weights_only=True)
            if state['key'] != self.key:
                raise ValueError('断点与数据版本、处理方案、训练参数或运行环境不匹配')
            self.history = state['history']
            self.best_epoch, self.best = state['best_epoch'], state['best']
            net.load_state_dict(state['net'])
            optimizer.load_state_dict(state['optimizer'])
            self.scheduler.load_state_dict(state['scheduler'])
            torch.set_rng_state(state['rng'])
            if self.cuda:
                torch.cuda.set_rng_state(state['cuda_rng'])
        elif 'resume_from' in config:
            raise ValueError('缺少原训练断点')

    def finished(self):
        n = len(self.history)
        return n >= self.limit or n - self.best_epoch >= self.settings['patience']

    def record(self, loss, monitor):
        if not math.isfinite(loss) or not math.isfinite(monitor):
            raise ValueError('训练数值异常，请检查数据或降低学习率')
        epoch = len(self.history) + 1
        if not self.best_epoch or monitor < self.history[self.best_epoch - 1]['monitor']:
            self.best_epoch = epoch
            self.best = {k: v.detach().cpu().clone() for k, v in self.net.state_dict().items()}
        self.history.append(
            dict(epoch=epoch, loss=loss, monitor=monitor, lr=self.optimizer.param_groups[0]['lr'])
        )
        self.scheduler.step()
        if self.save:
            output = io.BytesIO()
            torch.save(
                dict(
                    key=self.key,
                    net=self.net.state_dict(),
                    optimizer=self.optimizer.state_dict(),
                    scheduler=self.scheduler.state_dict(),
                    rng=torch.get_rng_state(),
                    cuda_rng=torch.cuda.get_rng_state() if self.cuda else None,
                    best_epoch=self.best_epoch,
                    best=self.best,
                    history=self.history,
                ),
                output,
            )
            self.save(epoch, output.getvalue())

    def summary(self):
        return dict(
            best_epoch=self.best_epoch,
            epochs=len(self.history),
            stopped=len(self.history) < self.limit,
            monitor_rows=len(self.rows),
            best_loss=self.history[self.best_epoch - 1]['monitor'],
        )
