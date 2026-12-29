"""Small fixed-topology PyTorch families, configured by bounded catalog parameters."""

import torch
from torch import nn
from torch.nn.utils.rnn import pack_padded_sequence

from .text import VOCABULARY


class Recurrent(nn.Module):
    def __init__(self, base, width, depth, dropout, outputs):
        super().__init__()
        self.bidirectional = base == 'bilstm'
        cell = {'rnn': nn.RNN, 'gru': nn.GRU, 'lstm': nn.LSTM, 'bilstm': nn.LSTM}[base]
        self.cell = cell(
            1,
            width,
            depth,
            batch_first=True,
            dropout=dropout if depth > 1 else 0,
            bidirectional=self.bidirectional,
        )
        self.head = nn.Sequential(
            nn.Dropout(dropout), nn.Linear(width * (2 if self.bidirectional else 1), outputs)
        )

    def forward(self, x):
        sequence, state = self.cell(x.unsqueeze(-1))
        if self.bidirectional:
            hidden = state[0]
            return self.head(torch.cat((hidden[-2], hidden[-1]), dim=1))
        return self.head(sequence[:, -1])


class TemporalConv(nn.Module):
    """Left padding only, so each hidden step depends on the past and the present."""

    def __init__(self, outputs, width, depth, dropout):
        super().__init__()
        self.stem = nn.Conv1d(1, width, 1)
        self.blocks = nn.ModuleList()
        for i in range(depth):
            dilation = 2**i
            block = []
            for _ in range(2):
                block.extend(
                    [
                        nn.ConstantPad1d((2 * dilation, 0), 0),
                        nn.Conv1d(width, width, 3, dilation=dilation),
                        nn.ReLU(),
                        nn.Dropout(dropout),
                    ]
                )
            self.blocks.append(nn.Sequential(*block))
        self.head = nn.Linear(width, outputs)

    def features(self, x):
        x = self.stem(x.unsqueeze(1))
        for block in self.blocks:
            x = torch.relu(x + block(x))
        return x

    def forward(self, x):
        return self.head(self.features(x)[:, :, -1])


class FeatureTransformer(nn.Module):
    """Each numeric column has its own affine tokenization; pool with a class token."""

    def __init__(self, inputs, outputs, width, depth, dropout, heads):
        super().__init__()
        self.scale = nn.Parameter(torch.randn(inputs, width) * 0.02)
        self.bias = nn.Parameter(torch.randn(inputs, width) * 0.02)
        self.cls = nn.Parameter(torch.randn(1, 1, width) * 0.02)
        self.blocks = nn.Sequential(
            *[
                nn.TransformerEncoderLayer(
                    width, heads, 2 * width, dropout, 'gelu', batch_first=True, norm_first=True
                )
                for _ in range(depth)
            ]
        )
        self.head = nn.Sequential(nn.LayerNorm(width), nn.GELU(), nn.Linear(width, outputs))

    def forward(self, x):
        tokens = x.unsqueeze(-1) * self.scale + self.bias
        inputs = torch.cat((self.cls.expand(len(x), -1, -1), tokens), dim=1)
        return self.head(self.blocks(inputs)[:, 0])


class TableResidual(nn.Module):
    def __init__(self, inputs, outputs, width, depth, dropout):
        super().__init__()
        self.stem = nn.Linear(inputs, width)
        self.blocks = nn.ModuleList(
            [
                nn.Sequential(
                    nn.LayerNorm(width),
                    nn.Linear(width, 2 * width),
                    nn.GELU(),
                    nn.Dropout(dropout),
                    nn.Linear(2 * width, width),
                )
                for _ in range(depth)
            ]
        )
        self.head = nn.Sequential(nn.LayerNorm(width), nn.Linear(width, outputs))

    def forward(self, x):
        x = self.stem(x)
        for block in self.blocks:
            x = x + block(x)
        return self.head(x)


class WideDeep(nn.Module):
    def __init__(self, inputs, outputs, width, depth, dropout):
        super().__init__()
        self.wide = nn.Linear(inputs, outputs)
        layers = []
        for i in range(depth):
            layers.extend([nn.Linear(width if i else inputs, width), nn.ReLU(), nn.Dropout(dropout)])
        self.deep = nn.Sequential(*layers, nn.Linear(width, outputs, bias=False))

    def forward(self, x):
        return self.wide(x) + self.deep(x)


class Attention(nn.Module):
    def __init__(self, inputs, outputs, width, depth, heads, dropout, image):
        super().__init__()
        self.image = image
        self.project = nn.Conv2d(3, width, 8, stride=8) if image else nn.Linear(1, width)
        self.position = nn.Parameter(torch.randn(1, 16 if image else inputs, width) * 0.02)
        self.blocks = nn.Sequential(
            *[
                nn.TransformerEncoderLayer(width, heads, width * 2, dropout, 'gelu', batch_first=True)
                for _ in range(depth)
            ]
        )
        self.head = nn.Linear(width, outputs)

    def forward(self, x):
        tokens = self.project(x).flatten(2).transpose(1, 2) if self.image else self.project(x.unsqueeze(-1))
        return self.head(self.blocks(tokens + self.position).mean(dim=1))


class Residual(nn.Module):
    def __init__(self, channels):
        super().__init__()
        self.path = nn.Sequential(
            nn.Conv2d(channels, channels, 3, padding=1, bias=False),
            nn.BatchNorm2d(channels),
            nn.ReLU(),
            nn.Conv2d(channels, channels, 3, padding=1, bias=False),
            nn.BatchNorm2d(channels),
        )

    def forward(self, x):
        return torch.relu(x + self.path(x))


class TextClassifier(nn.Module):
    """Character embeddings with a mask or packed sequence for variable-length rows."""

    def __init__(self, algorithm, outputs, width, length, dropout, depth=1, heads=1):
        super().__init__()
        self.kind = algorithm
        self.embed = nn.Embedding(VOCABULARY, width, padding_idx=0)
        if algorithm == 'text_cnn':
            self.filters = nn.ModuleList(nn.Conv1d(width, width, k, padding=k // 2) for k in (3, 5, 7))
            features = 3 * width
        elif algorithm == 'text_gru':
            self.encoder = nn.GRU(
                width, width, depth, batch_first=True, bidirectional=True, dropout=dropout if depth > 1 else 0
            )
            features = 2 * width
        else:
            self.position = nn.Parameter(torch.randn(1, length, width) * 0.02)
            self.blocks = nn.ModuleList(
                nn.TransformerEncoderLayer(width, heads, 2 * width, dropout, 'gelu', batch_first=True)
                for _ in range(depth)
            )
            features = width
        self.head = nn.Sequential(nn.Dropout(dropout), nn.Linear(features, outputs))

    def forward(self, ids):
        valid = ids.ne(0)
        lengths = valid.sum(dim=1)
        x = self.embed(ids)
        if self.kind == 'text_cnn':
            x = x.transpose(1, 2)
            pooled = [
                torch.relu(layer(x)).masked_fill(~valid[:, None, :], 0).amax(dim=2) for layer in self.filters
            ]
            features = torch.cat(pooled, dim=1)
        elif self.kind == 'text_gru':
            packed = pack_padded_sequence(x, lengths.cpu(), batch_first=True, enforce_sorted=False)
            _, h = self.encoder(packed)
            features = torch.cat((h[-2], h[-1]), dim=1)
        else:
            x = x + self.position
            for block in self.blocks:
                x = block(x, src_key_padding_mask=~valid)
            features = x.masked_fill(~valid[:, :, None], 0).sum(dim=1) / lengths[:, None]
        return self.head(features)


class GraphConvolution(nn.Module):
    """Symmetric degree normalization, shared node weights and invariant readout."""

    def __init__(self, outputs, width, dropout):
        super().__init__()
        self.register_buffer('edges', torch.triu_indices(8, 8, offset=1), persistent=False)
        self.first = nn.Linear(2, width)
        self.second = nn.Linear(width, width)
        self.classify = nn.Sequential(nn.Dropout(dropout), nn.Linear(width * 2, outputs))

    def forward(self, x):
        a = x.new_zeros(len(x), 8, 8)
        a[:, self.edges[0], self.edges[1]] = x[:, 8:]
        a = a + a.transpose(1, 2) + torch.eye(8, device=x.device, dtype=x.dtype)
        degree = a.sum(2, keepdim=True)
        norm = degree.rsqrt()
        adjacency = a * norm * norm.transpose(1, 2)
        h = torch.cat((x[:, :8, None], (degree - 1) / 7), dim=2)
        h = self.first(adjacency @ h).relu()
        h = self.second(adjacency @ h).relu()
        return self.classify(torch.cat((h.mean(1), h.amax(1)), dim=1))


class PairedLabels(nn.Module):
    def __init__(self):
        super().__init__()
        self.shared = nn.Sequential(nn.Linear(4, 32), nn.ReLU(), nn.Linear(32, 16), nn.ReLU())
        self.refund = nn.Linear(16, 1)
        self.late = nn.Linear(16, 1)

    def forward(self, x):
        h = self.shared(x)
        return torch.cat([self.refund(h), self.late(h)], dim=1).sigmoid()


class Bounds(nn.Module):
    def forward(self, x):
        # Origin and span, with at least one pixel per side.
        p = x.sigmoid()
        start = p[:, 1:3] * (7 / 8)
        end = start + 1 / 8 + (7 / 8 - start) * p[:, 3:]
        return torch.cat([p[:, :1], start, end], dim=1)


def preset(algorithm, inputs, outputs, params):
    if algorithm == 'dual_net':
        return PairedLabels()
    if algorithm in ('box_net', 'mask_net'):
        backbone = [
            nn.Unflatten(1, (1, 8, 8)),
            nn.Conv2d(1, 8, 3, padding=1),
            nn.ReLU(),
            nn.Conv2d(8, 16, 3, padding=1),
            nn.ReLU(),
        ]
        if algorithm == 'mask_net':
            return nn.Sequential(*backbone, nn.Conv2d(16, 1, 1), nn.Flatten(), nn.Sigmoid())
        return nn.Sequential(
            *backbone, nn.Flatten(), nn.Linear(1024, 32), nn.ReLU(), nn.Linear(32, 5), Bounds()
        )
    if algorithm == 'graph_conv':
        if inputs != 36:
            raise ValueError('图分类需要 8 个节点值和 28 个边标志。')
        return GraphConvolution(outputs, **params)
    if algorithm.startswith('text_'):
        return TextClassifier(algorithm, outputs, **params)
    base = algorithm.removesuffix('_reg')
    width = params.get('width')
    tables = {'wide_deep': WideDeep, 'tab_resnet': TableResidual, 'ft_transformer': FeatureTransformer}
    if base in tables:
        return tables[base](inputs, outputs, **params)
    if base == 'tcn':
        return TemporalConv(outputs, **params)
    if base in ('rnn', 'gru', 'lstm', 'bilstm'):
        return Recurrent(base, **params, outputs=outputs)
    if base in ('vit', 'transformer'):
        return Attention(inputs, outputs, **params, image=base == 'vit')
    if base == 'conv1d':
        layers = [nn.Unflatten(1, (1, inputs))]
        for i in range(params['depth']):
            layers.extend(
                [nn.Conv1d(width if i else 1, width, 3, padding=1), nn.ReLU(), nn.Dropout(params['dropout'])]
            )
        return nn.Sequential(*layers, nn.Flatten(), nn.Linear(width * inputs, outputs))
    if base == 'mlp':
        layers = []
        for i in range(params['depth']):
            layers.extend(
                [nn.Linear(width if i else inputs, width), nn.ReLU(), nn.Dropout(params['dropout'])]
            )
        return nn.Sequential(*layers, nn.Linear(width, outputs))
    if base == 'autoencoder':
        latent = params['latent']
        return nn.Sequential(
            nn.Linear(inputs, width),
            nn.ReLU(),
            nn.Linear(width, latent),
            nn.Linear(latent, width),
            nn.ReLU(),
            nn.Linear(width, inputs),
        )
    if base in ('resnet', 'separable'):
        c = params['channels']
        layers = [nn.Conv2d(3, c, 3, padding=1), nn.ReLU(), nn.MaxPool2d(2)]
        if base == 'resnet':
            layers.extend(Residual(c) for _ in range(params['depth']))
        else:
            for _ in range(2):
                layers.extend(
                    [
                        nn.Conv2d(c, c, 3, padding=1, groups=c),
                        nn.ReLU(),
                        nn.Conv2d(c, c * 2, 1),
                        nn.ReLU(),
                        nn.MaxPool2d(2),
                    ]
                )
                c *= 2
        return nn.Sequential(*layers, nn.AdaptiveAvgPool2d(1), nn.Flatten(), nn.Linear(c, outputs))
    raise ValueError('未知网络类型')
