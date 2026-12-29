"""Authenticated read-only JSON catalog routes. Binary downloads stay in the HTTP handler."""

import re

from dataforge import storage as s
from dataforge.datasets import catalog, invoice
from dataforge.datasets.catalog import public_dataset
from dataforge.evaluation import engine, python_runtime
from dataforge.evaluation.experiments import public_experiment
from dataforge.models import providers, sft
from dataforge.platform import commands, projects
from dataforge.platform.access import ProjectContext
from dataforge.scenarios import workshop
from dataforge.training import assessments, checks
from dataforge.training.catalog import public_catalog


def state():
    official = catalog.status()
    datasets = s.all_of('datasets')
    warning = s.fixed_invoice_warning(any(d['id'] == invoice.DATASET for d in datasets))
    experiments = s.history()
    return {
        'models': [dict(s.public_model(m), snapshot_id=s.digest(m)) for m in s.all_of('models')],
        'invoice_warning': warning,
        'datasets': [
            public_dataset(d)
            for d in datasets
            if d['id'] != 'invoice-zh-v1' and not (warning and d['id'] == invoice.DATASET)
        ],
        'recent_dataset_ids': s.recent_dataset_ids(experiments, datasets),
        'experiments': [public_experiment(e) for e in experiments],
        'protocol': engine.PROTOCOL,
        'official_dab': official,
        'capabilities': {
            'providers': providers.CATALOG,
            'max_concurrency': engine.MAX_CONCURRENCY,
            'ocr_prompt': invoice.default_prompt(),
            'ocr_type_rule': invoice.TYPE_RULE,
            'ocr_prompt_limit': invoice.PROMPT_LIMIT,
            'thinking_levels': True,
            'thinking': True,
            'python': python_runtime.AVAILABLE,
            'python_runtime': python_runtime.RUNTIME,
            'official_validator': bool(official.get('datasets')),
            'official_validator_scope': [
                d['name'] + '/' + q for d in official.get('datasets', []) for q in d['task_ids']
            ],
            'databases': ['sqlite', 'duckdb', 'postgres', 'mongodb'],
        },
    }


def _training(path, project, training):
    if path == '/api/training/catalog':
        return public_catalog()
    scope = project.training_scope
    match = re.fullmatch(r'/api/training(?:/([a-f0-9]{32}))?', path)
    if match:
        result = training.state(scope, match[1]) if training else {'worker': None, 'jobs': [], 'datasets': []}
        return dict(
            result, enabled=bool(training), username=project.username, training_only=not project.full_access
        )
    if not training:
        return None
    if path == '/api/training/assessments':
        return assessments.listing(training, scope)
    match = re.fullmatch(r'/api/training/assessments/([a-f0-9]{32})', path)
    if match:
        return assessments.read(training, match[1], scope)
    match = re.fullmatch(r'/api/training/assessments/compare/([a-f0-9]{32})/([a-f0-9]{32})', path)
    if match:
        return assessments.compare(training, match[1], match[2], scope)
    match = re.fullmatch(r'/api/training/checks/([a-f0-9]{32})', path)
    if match:
        return checks.get(training, match[1], scope)
    match = re.fullmatch(r'/api/training/compare/([a-f0-9]{32})/([a-f0-9]{32})', path)
    if match:
        return training.compare(match[1], match[2], scope)
    match = re.fullmatch(r'/api/training/submissions/([a-f0-9]{32})', path)
    if match:
        commands.repair_lookup(project, training, match[1], ('train',))
        return training.submission(match[1], scope)
    return None


def read(path, project: ProjectContext, server, session_key):
    """Return a JSON payload or None to continue with non-catalog routes."""
    full = project.full_access
    if path == '/api/workspace' or (path == '/api/state' and full):
        return {
            **(state() if full else dict(models=[], datasets=[], experiments=[])),
            'username': project.username,
            'admin': project.admin,
            'can_evaluate': full,
            'ops_enabled': bool(full and server.operations.path),
            'training_enabled': bool(server.training),
            'agent_pending': server.agents.pending(session_key) if full else 0,
            'agent_busy': server.agents.busy(session_key) if full else False,
        }
    if path == '/api/training' or path.startswith('/api/training/'):
        return _training(path, project, server.training)
    if not full:
        return None
    if path == '/api/reports/index':
        # Only for the report center. Never infer a retest from a name or a mutable bank.
        with s.connect() as db:
            offline = sft.report_index(db)
            retests = [
                row[0]
                for row in db.execute("""
                SELECT id FROM objects WHERE kind='experiments'
                AND EXISTS (SELECT 1 FROM json_each(payload,'$.manifest.datasets') AS d
                    WHERE json_extract(d.value,'$.source') IN ('scenario-table','scenario-text')
                    AND json_type(d.value,'$.retest_source.experiment_id')='text')
                ORDER BY id""")
            ]
        reports = (
            assessments.listing(server.training, project.training_scope)['reports'] if server.training else []
        )
        return dict(
            username=project.username,
            enabled=projects.index(project)['enabled'],
            retests=retests,
            **({'sft': offline} if offline else {}),
            assessments=[
                {k: row[k] for k in ('id', 'name', 'owner', 'created', 'samples', 'data_sha256') if k in row}
                for row in reports
            ],
        )
    if path == '/api/users':
        return server.accounts.users()
    parts = path.strip('/').split('/')
    if len(parts) == 3 and parts[:2] == ['api', 'submissions']:
        commands.repair_lookup(project, None, parts[2], commands.EVALUATION)
        receipt = s.get('submissions', parts[2], missing_ok=True)
        if not receipt:
            return {'experiment_ids': []}
        ids = [
            ident
            for ident in receipt['experiment_ids']
            if s.get('experiments', ident, detail=False, missing_ok=True)
        ]
        return {'id': receipt['id'], 'experiment_ids': ids}
    if path == '/api/scenarios':
        return workshop.summaries()
    if len(parts) == 3 and parts[:2] == ['api', 'scenarios']:
        return workshop.get(parts[2])
    if len(parts) == 3 and parts[:2] == ['api', 'datasets']:
        return public_dataset(s.get('datasets', parts[2]), True)
    if len(parts) == 3 and parts[:2] == ['api', 'experiments']:
        return public_experiment(s.get('experiments', parts[2]), True)
    if len(parts) == 4 and parts[:2] == ['api', 'experiments'] and parts[3] == 'snapshot':
        exp = s.get('experiments', parts[2], detail=False)
        snapshot = public_experiment(exp, True)
        for key in ('results', 'live_trace', 'live_trials', 'current', 'performance'):
            snapshot.pop(key, None)
        return snapshot
    return None
