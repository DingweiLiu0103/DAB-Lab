"""Browser evidence adapters. Pass through the original result after a completed action."""

import logging
import sqlite3
from contextlib import contextmanager

from dataforge import storage
from dataforge.platform import audit


def dashboard(ctx, query, training):
    if query.keys() - {'project', 'before'} or any(len(v) != 1 for v in query.values()):
        raise ValueError('审计查询参数无效。')
    return audit.dashboard(ctx, training=training, **{key: values[0] for key, values in query.items()})


def start(server):
    modes = {
        'training': server.training,
        'training_only': server.training_origin,
        'platform': server.platform_origin,
        'operations': server.operations.path,
        'dolphin': server.dolphin_port,
        'container': server.container,
        'etl': server.etl and server.etl.client,
    }
    audit.deployment([name for name, enabled in modes.items() if enabled])
    return audit.start(server.training)


def record(ctx, action, target='', version='', *, result='success'):
    # An external operation may already have spent budget or consumed an
    # approval. Do not signal that it should be submitted again.
    try:
        with storage.connect() as db:
            db.execute('PRAGMA busy_timeout=500')
            audit.record(ctx, action, target=target, version=version, result=result, db=db)
    except (OSError, sqlite3.Error, TypeError, ValueError):
        logging.warning('操作审计写入失败，请核对工作区存储。')


@contextmanager
def probe(ctx):
    try:
        yield
    except Exception:
        # Before validation there is no trustworthy target identifier.
        record(ctx, 'model.egress', result='failed')
        raise


def experiment(ctx, receipt):
    for item in receipt.get('experiments', [receipt]):
        version = item.get('protocol_hash', '')
        record(ctx, 'experiment.run', item['id'], version)
        # Queue admission is not evidence that the provider executed a call.
        for model in item.get('models', []):
            record(ctx, 'model.egress', model['id'], version, result='pending')
    return receipt


def decision(ctx, receipt):
    status = receipt['status']
    action = 'agent.approve' if status == 'approved' else 'agent.reject'
    record(ctx, action, receipt['action_id'], result=status)
    if status == 'approved':
        result = receipt['result']
        if receipt['kind'] == 'run':
            for ident in result.get('experiment_ids', []):
                record(ctx, 'experiment.run', ident)
            for model in receipt['preview'].get('models', []):
                record(ctx, 'model.egress', model['model_id'], result='pending')
        elif receipt['kind'] == 'cancel':
            record(ctx, 'experiment.cancel', result['experiment_id'])


def operation(ctx, action):
    # Never pass terminal input, paths, passwords or bridge output.
    if action == 'connect':
        record(ctx, 'operations.connect', 'operations')
    elif action == 'delete':
        record(ctx, 'data.delete', 'operations')
    elif action in ('mkdir', 'write', 'rename', 'extract'):
        record(ctx, 'operations.change', 'operations')
