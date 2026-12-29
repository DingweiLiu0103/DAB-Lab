"""One schema and implementation per operation, independent of the transport."""

from dataclasses import dataclass
from functools import cached_property
from typing import Annotated, Callable, get_type_hints

from pydantic import BaseModel, ConfigDict, Field, ValidationError

SCOPES = {
    'catalog': '模型与数据集目录',
    'projects': '指定项目只读查询',
    'flows': '单份项目流程草稿与操作申请',
    'datasets': '创建、导入、设计题集和申请发布',
    'experiments': '申请运行评测，跟踪和申请取消本连接的实验',
    'reports': '查看历史实验、汇总指标与逐题得分',
}
TOOLS = {}
Id = Annotated[str, Field(min_length=1, max_length=160)]


class Args(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False, str_strip_whitespace=True)


def parse(cls, value):
    try:
        return cls.model_validate(value)
    except ValidationError as exc:
        problem = exc.errors(include_input=False, include_url=False)[0]
        field = '.'.join(str(x)[:48] for x in problem['loc']) or '请求'
        raise ValueError(f"参数 {field} 有误 · {problem['msg'][:120]}") from None


def _schema(cls, native):
    # MCP, OpenAPI and DSH all receive self-contained schemas. The native tool
    # registry supports a subset of JSON Schema. Full checks always run in Python.
    schema = cls.model_json_schema()
    definitions = schema.pop('$defs', {})

    def expand(node):
        if '$ref' in node:
            node = {**definitions[node['$ref'].split('/')[-1]], **node}
        out = {}
        for key, value in node.items():
            if key in ('title', '$ref') or (key == 'default' and value is None):
                continue
            if key == 'properties':
                out[key] = {name: expand(prop) for name, prop in value.items()}
            elif key == 'items':
                out[key] = expand(value)
            elif not native or key in (
                'description',
                'type',
                'required',
                'enum',
                'const',
                'additionalProperties',
            ):
                out[key] = value
        return out

    return expand(schema)


@dataclass(frozen=True)
class Tool:
    name: str
    label: str
    description: str
    scope: str
    args: type[Args]
    execute: Callable
    writes: bool
    external_only: bool

    @cached_property
    def schema(self):
        return _schema(self.args, False)

    @cached_property
    def native(self):
        return dict(name=self.name, description=self.description, parameters=_schema(self.args, True))

    def public(self):
        return dict(
            name=self.name,
            title=self.label,
            description=self.description,
            inputSchema=self.schema,
            annotations=dict(
                readOnlyHint=not self.writes,
                destructiveHint=self.name == 'write_questions',
                openWorldHint=False,
            ),
        )


def tool(scope, label, *, writes=False, external_only=False):
    def register(fn):
        if fn.__name__ in TOOLS or scope not in SCOPES:
            raise RuntimeError('Invalid agent tool registration')
        TOOLS[fn.__name__] = Tool(
            fn.__name__,
            label,
            (fn.__doc__ or label).strip(),
            scope,
            get_type_hints(fn)['args'],
            fn,
            writes,
            external_only,
        )
        return fn

    return register


def visible(grant):
    allowed = {}
    for name, item in TOOLS.items():
        if item.scope not in grant.scopes or (grant.embedded and item.external_only):
            continue
        if name in ('experiment_status', 'compare_models', 'question_outcomes') and not grant.scopes & {
            'reports',
            'experiments',
        }:
            continue
        if name == 'get_action' and not grant.scopes & {'datasets', 'experiments'}:
            continue
        allowed[name] = item
    return allowed


def openapi(grant):
    paths = {}
    for name, item in visible(grant).items():
        paths['/api/v1/tools/' + name] = {
            'post': {
                'operationId': name,
                'summary': item.label,
                'description': item.description,
                'tags': [item.scope],
                'requestBody': {'required': True, 'content': {'application/json': {'schema': item.schema}}},
                'responses': {
                    '200': {
                        'description': '工具结果',
                        'content': {'application/json': {'schema': {'type': 'object'}}},
                    },
                    '400': {'description': '参数、版本或业务校验失败'},
                    '401': {'description': '连接已过期或未授权'},
                    '403': {'description': '当前连接无此权限'},
                },
            }
        }
    return {
        'openapi': '3.1.0',
        'info': {'title': 'DataForge tools', 'version': '1.0.0'},
        'components': {'securitySchemes': {'lab': {'type': 'http', 'scheme': 'bearer'}}},
        'security': [{'lab': []}],
        'paths': paths,
    }
