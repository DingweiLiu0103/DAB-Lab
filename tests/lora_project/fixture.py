"""Generate an offline model for the isolated worker test. No pretrained artifacts."""

import json
from pathlib import Path

import torch
from tokenizers import Tokenizer, models, pre_tokenizers
from transformers import LlamaConfig, LlamaForCausalLM, PreTrainedTokenizerFast


def generate(root):
    base = root / 'base'
    torch.manual_seed(73)
    vocab = [
        '[UNK]',
        '[PAD]',
        '[EOS]',
        '[user]',
        '[assistant]',
        '[system]',
        'A',
        'B',
        'zone',
        'private',
        'rule',
    ]
    vocab.extend(f'{part}{n}' for part in ('T', 'V', 'H') for n in range(16))
    tokenizer = Tokenizer(
        models.WordLevel(dict(zip(vocab, range(len(vocab)), strict=True)), unk_token=vocab[0])
    )
    tokenizer.pre_tokenizer = pre_tokenizers.WhitespaceSplit()
    tok = PreTrainedTokenizerFast(
        tokenizer_object=tokenizer,
        unk_token=vocab[0],
        pad_token=vocab[1],
        eos_token=vocab[2],
        additional_special_tokens=vocab[3:6],
    )
    tok.chat_template = (
        "{% for msg in messages %}[{{msg.role}}] {{msg.content}} {{eos_token}} {% endfor %}"
        "{% if add_generation_prompt %}[assistant] {% endif %}"
    )
    tok.save_pretrained(base)
    model = LlamaForCausalLM(
        LlamaConfig(
            vocab_size=len(tok),
            hidden_size=32,
            intermediate_size=64,
            num_hidden_layers=1,
            num_attention_heads=4,
            num_key_value_heads=2,
            max_position_embeddings=128,
            pad_token_id=1,
            eos_token_id=2,
            bos_token_id=None,
        )
    )
    model.save_pretrained(base, safe_serialization=True)
    data = root / 'data'
    data.mkdir()
    for part, count, code in [('train', 16, 'T'), ('validation', 4, 'V'), ('test', 4, 'H')]:
        with (data / (part + '.jsonl')).open('x', encoding='utf8') as f:
            for n in range(count):
                label = 'AB'[n % 2]
                messages = [
                    dict(role='system', content='private rule'),
                    dict(role='user', content=f'{code}{n} zone {label}'),
                    dict(role='assistant', content=label),
                ]
                if n == 0 and part == 'train':
                    messages.extend([dict(role='user', content='T0 A'), dict(role='assistant', content='A')])
                print(json.dumps(dict(group_id=code + str(n), messages=messages)), file=f)


if __name__ == '__main__':
    generate(Path('/out'))
