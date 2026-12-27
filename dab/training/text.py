"""Bounded character classification, usable without an external tokenizer or corpus."""

import csv
import io
from collections import Counter

import numpy as np

VOCABULARY = 4096
MAX_CHARS = 512
MAX_TOTAL = 1_000_000


def normalize(value):
    clean = ' '.join(value.split())
    if not clean or not clean.isprintable() or len(clean) > MAX_CHARS:
        raise ValueError('文本应为 1–512 个可打印字符')
    return clean


def read_text(data, *, labeled=True):
    reader = csv.reader(io.StringIO(data.decode('utf-8-sig'), newline=''), strict=True)
    header = [v.strip() for v in next(reader, [])]
    columns = 2 if labeled else 1
    if (
        len(set(header)) != columns
        or len(header) != columns
        or any(not v or len(v) > 80 or not v.isprintable() for v in header)
    ):
        raise ValueError(
            '文本分类 CSV 需要两列不同的列名，第一列文本、第二列类别'
            if labeled
            else '预测 CSV 只需要带列名的一列文本'
        )
    texts, labels = [], []
    total = 0
    for i, row in enumerate(reader, 2):
        if len(row) != columns:
            raise ValueError(f'第 {i} 行应有 {columns} 列')
        try:
            text = normalize(row[0])
        except ValueError as exc:
            raise ValueError(f'第 {i} 行{exc}') from None
        total += len(text)
        if len(texts) >= 20000 or total > MAX_TOTAL:
            raise ValueError('文本分类最多 20,000 行，合计最多 100 万个字符')
        texts.append(text)
        if not labeled:
            continue
        label = row[1].strip()
        if not label or not label.isprintable() or len(label) > 64:
            raise ValueError(f'第 {i} 行类别应为 1–64 个可打印字符')
        labels.append(label)
    return np.asarray(texts, dtype=object), labels, header[:1]


def example_text():
    groups = {
        '物流': ['帮我查一下配送进度', '快递何时能送到', '需要修改收货地址', '如何追踪物流'],
        '售后': ['商品破损想换货', '能否申请退货', '请问如何办理维修', '售后保修期多久'],
        '付款': ['支付时出现错误', '能否使用银行卡', '在哪里申请发票', '订单被重复扣款'],
    }
    texts, labels = [], []
    for label, templates in groups.items():
        for prefix in ('你好，', '咨询一下，', '麻烦客服，', '请帮忙，', '打扰了，'):
            for text in templates:
                for suffix in ('？', '，谢谢。', '，请回复。', '。', '呢？', '，比较着急。'):
                    texts.append(prefix + text + suffix)
                    labels.append(label)
    return np.asarray(texts, dtype=object), labels, ['文本']


def encode(texts, vocabulary, length):
    # Zero is padding. One is reserved for characters unseen during training.
    ids = {char: i for i, char in enumerate(vocabulary, 2)}
    values = np.zeros((len(texts), length), dtype=np.int64)
    for index, text in enumerate(texts):
        seq = [ids.get(char, 1) for char in text[:length]]
        values[index, : len(seq)] = seq
    return values


def prepare_text(texts, train, valid, meta, length):
    if len(set(texts[train])) < 2:
        raise ValueError('训练文本完全相同，请增加不同的样本')
    meta.update(modality='text', characters=[min(map(len, texts)), max(map(len, texts))])
    if length is None:
        # TfidfVectorizer is part of the estimator, fitted only on the training fold.
        meta.update(preprocessing='character TF-IDF, ngrams 1–2')
        return texts
    counts = Counter(char for i in train for char in texts[i][:length])
    vocab = [c for c, _ in counts.most_common(VOCABULARY - 2)]
    ids = encode(texts, vocab, length)
    if len(np.unique(ids[train], axis=0)) < 2:
        raise ValueError('截断后的训练文本完全相同，请增加截断长度')
    meta.update(
        preprocessing='character ids, PAD=0, UNK=1',
        vocabulary=vocab,
        vocabulary_size=len(vocab),
        length=length,
        truncated=sum(len(t) > length for t in texts),
        unknown_characters=int((ids[valid] == 1).sum()),
    )
    return ids
