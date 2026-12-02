"""Typed assembly graphs. User expressions are interpreted, never executed as Python."""
import ast
import math
import operator
import re
from graphlib import CycleError, TopologicalSorter
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


OBS = 'panda.proprioception.world_m_wxyz.v1'
GOAL = 'panda.tcp_goal.absolute_world_m_wxyz.v1'
POSE = 'panda.tcp_command.absolute_world_m_wxyz.v1'
RECEIPT = 'panda.tcp_receipt.world_m_wxyz.v1'
LOOP = 'harness.continue.v1'
SCHEMA = 'tieract-harness-v1'

PORTS = {
    OBS: '本体观测 · 世界坐标 / 米 / wxyz',
    GOAL: '末端目标 · 世界坐标绝对位姿 / 米 / wxyz',
    POSE: '受限末端指令 · 世界坐标 / 米 / wxyz',
    RECEIPT: '实测回执 · 世界坐标 / 米 / wxyz',
    LOOP: '继续观察 · 受轮次和时间预算约束',
}
FORMULA_INPUTS = ('x', 'y', 'z', 'x0', 'y0', 'z0', 'grip', 'round')
FORMULA_EXAMPLE = '(0, 0, 0.02, grip, 1.0)'


def parameters(label, initial, low, high, step):
    return {'label': label, 'default': initial, 'min': low, 'max': high, 'step': step}


POSITION_PARAMS = {
    'dx': parameters('X 方向位移 / 米', 0., -.10, .10, .001),
    'dy': parameters('Y 方向位移 / 米', 0., -.10, .10, .001),
    'dz': parameters('Z 方向位移 / 米', .02, -.05, .10, .001),
    'duration_s': parameters('单次动作时长 / 秒', 1., .2, 4., .1),
}


MODULES = {
    'observe': {'name': '本体观测', 'role': 'observe', 'description': '读取当前与初始末端位姿及夹爪设定。',
                'inputs': {}, 'outputs': {'state': OBS}},
    'observe_rgb': {'name': '相机与本体观测', 'role': 'observe', 'description': '采集三路相机证据，并输出本体状态。',
                    'inputs': {}, 'outputs': {'state': OBS}},
    'relative_goal': {'name': '末端位移规划', 'role': 'plan', 'description': '相对初始位姿设置目标，反馈迭代时不会累加位移。',
                      'inputs': {'state': OBS}, 'outputs': {'goal': GOAL},
                      'params': POSITION_PARAMS},
    'observe_goal': {'name': '本体定位策略', 'role': 'observe', 'covers': ['observe', 'plan'],
                     'description': '同一模块完成末端状态读取与相对位移规划，输出观测和目标。',
                     'inputs': {}, 'outputs': {'state': OBS, 'goal': GOAL}, 'params': POSITION_PARAMS},
    'formula_goal': {'name': '自定义末端策略', 'role': 'plan', 'description': '编写表达式并输出三轴位移、夹爪比例和动作时间。',
                     'inputs': {'state': OBS}, 'outputs': {'goal': GOAL}, 'custom': True},
    'goal_offset': {'name': '目标校正', 'role': 'adjust', 'description': '在规划与控制之间修正末端目标。',
                    'inputs': {'goal': GOAL}, 'outputs': {'goal': GOAL},
                    'params': {'dz': parameters('Z 方向校正 / 米', .0, -.02, .02, .001)}},
    'adapter': {'name': '动作适配', 'role': 'adapt', 'description': '限制步幅，并可用上轮实测回执修正控制偏差。',
                'inputs': {'state': OBS, 'goal': GOAL}, 'outputs': {'pose': POSE},
                'params': {'limit_m': parameters('单轮最大位移 / 米', .025, .003, .05, .001),
                           'feedback_gain': parameters('实测误差修正增益', .85, 0., 1., .05)}},
    'execute': {'name': '仿真执行', 'role': 'execute', 'description': '通过现有 MuJoCo 控制器执行并读取实际回执。',
                'inputs': {'pose': POSE}, 'outputs': {'receipt': RECEIPT}},
    'feedback': {'name': '反馈与终止', 'role': 'feedback', 'description': '按实测位置判断是否继续，最终结果由仿真独立验收。',
                 'inputs': {'receipt': RECEIPT}, 'outputs': {'again': LOOP},
                 'params': {'tolerance_m': parameters('停止容差 / 米', .004, .001, .012, .001)}},
}


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)


class ModuleNode(Strict):
    id: str = Field(pattern=r'^[a-zA-Z][a-zA-Z0-9_-]{0,35}$')
    module: str = Field(pattern=r'^[a-z][a-z0-9_:-]{0,65}$')
    label: str = Field(default='', max_length=60, pattern=r'^[^\x00-\x1f\x7f]*$')
    # Diagram positions are signed. Robot action coordinates have separate bounds.
    x: float = Field(default=24, ge=-1_000_000, le=1_000_000)
    y: float = Field(default=24, ge=-1_000_000, le=1_000_000)
    params: dict[str, float] = Field(default_factory=dict, max_length=8)
    source: str = Field(default='', max_length=1200)
    origin: str = Field(default='', max_length=100, pattern=r'^[^\x00-\x1f\x7f]*$')


class Wire(Strict):
    source: str = Field(max_length=36)
    out: str = Field(max_length=20)
    target: str = Field(max_length=36)
    into: str = Field(max_length=20)
    kind: Literal['data', 'feedback'] = 'data'


class HarnessGraph(Strict):
    schema_version: Literal['tieract-harness-v1'] = SCHEMA
    nodes: list[ModuleNode] = Field(default_factory=list, max_length=40)
    edges: list[Wire] = Field(default_factory=list, max_length=100)


OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
       ast.Div: operator.truediv, ast.UAdd: operator.pos, ast.USub: operator.neg,
       ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt,
       ast.GtE: operator.ge, ast.Eq: operator.eq, ast.NotEq: operator.ne}
FUNCTIONS = {'min': min, 'max': max, 'abs': abs}


def finite(number):
    if type(number) not in (int, float) or abs(number) > 1e6 or not math.isfinite(number):
        raise ValueError('表达式必须返回有限数值，且中间数值不能超过 100 万。')
    return float(number)


def parse_formula(source):
    try:
        tree = ast.parse(source.strip(), mode='eval')
    except (SyntaxError, RecursionError) as exc:
        raise ValueError('表达式语法有误。') from exc
    if not isinstance(tree.body, (ast.Tuple, ast.List)) or len(tree.body.elts) != 5:
        raise ValueError('请返回 5 个值 (dx, dy, dz, 夹爪开度, 时长)。')
    allowed = (ast.Expression, ast.Tuple, ast.List, ast.Constant, ast.Name, ast.Load, ast.BinOp,
               ast.UnaryOp, ast.Compare, ast.IfExp, ast.Call, *OPS)
    nodes = list(ast.walk(tree))
    if len(nodes) > 150:
        raise ValueError('表达式超过复杂度上限。请拆分模块。')
    for node in nodes:
        if not isinstance(node, allowed):
            raise ValueError('表达式支持数字、条件和 min / max / abs。请检查语法与可用输入。')
        if isinstance(node, ast.Constant):
            finite(node.value)
        if isinstance(node, ast.Name) and node.id not in (*FORMULA_INPUTS, *FUNCTIONS):
            raise ValueError('表达式引用了未知变量。')
        if isinstance(node, ast.Call):
            arity = (1, 1) if isinstance(node.func, ast.Name) and node.func.id == 'abs' else (2, 5)
            if (not isinstance(node.func, ast.Name) or node.func.id not in FUNCTIONS or node.keywords
                    or not arity[0] <= len(node.args) <= arity[1]):
                raise ValueError('检查 min、max 或 abs 的参数。')
    return tree.body.elts


def scalar(node, values):
    if isinstance(node, ast.Constant):
        return finite(node.value)
    if isinstance(node, ast.Name) and node.id in values:
        return finite(values[node.id])
    if isinstance(node, ast.BinOp):
        return finite(OPS[type(node.op)](scalar(node.left, values), scalar(node.right, values)))
    if isinstance(node, ast.UnaryOp):
        return finite(OPS[type(node.op)](scalar(node.operand, values)))
    if isinstance(node, ast.IfExp):
        return scalar(node.body if scalar(node.test, values) else node.orelse, values)
    if isinstance(node, ast.Compare):
        left = scalar(node.left, values)
        for op, right_node in zip(node.ops, node.comparators):
            right = scalar(right_node, values)
            if not OPS[type(op)](left, right):
                return 0.
            left = right
        return 1.
    if isinstance(node, ast.Call):
        return finite(FUNCTIONS[node.func.id](*(scalar(arg, values) for arg in node.args)))
    raise ValueError('此处需要一个数值表达式。')


def formula(elements, current, initial, grip, round_number):
    values = dict(zip(FORMULA_INPUTS, (*current, *initial, grip, round_number)))
    try:
        dx, dy, dz, width, seconds = (scalar(node, values) for node in elements)
    except ZeroDivisionError as exc:
        raise ValueError('表达式遇到除以零。') from exc
    if max(abs(dx), abs(dy), abs(dz)) > .10 or not 0 <= width <= 1 or not .2 <= seconds <= 4:
        raise ValueError('位移须在 ±0.10 米内，夹爪开度在 0–1 内，动作时长在 0.2–4 秒内。')
    return dx, dy, dz, width, seconds


def module_params(node):
    return {key: node.params.get(key, spec['default'])
            for key, spec in MODULES[node.module].get('params', {}).items()}


def check_graph(graph):
    """Return locatable evidence and a schedule derived exclusively from wired ports."""
    problems = []

    def issue(stage, message, *, node=None, edge=None):
        problems.append({'stage': stage, 'status': 'blocked', 'message': message,
                         **({'node': node} if node else {}), **({'edge': edge} if edge is not None else {})})

    nodes = {node.id: node for node in graph.nodes}
    if len(nodes) != len(graph.nodes):
        issue('structure', '模块标识重复。')
    roles = {}
    inputs = {}
    required = {}
    seen_edges = set()
    feedback_links = []
    for node in graph.nodes:
        spec = MODULES.get(node.module)
        if spec is None:
            issue('environment', '参考模块需要替换为适配当前环境的实现。', node=node.id)
            continue
        for role in spec.get('covers', [spec['role']]):
            roles.setdefault(role, []).append(node.id)
        required[node.id] = spec['inputs']
        for key, value in node.params.items():
            bound = spec.get('params', {}).get(key)
            if bound is None or not bound['min'] <= value <= bound['max']:
                issue('contract', f'参数 {key} 不在模块定义范围。', node=node.id)
        if spec.get('custom'):
            try:
                compiled = parse_formula(node.source)
                for current, initial, grip, step in (
                    ((.43, .0, .31), (.43, .0, .31), 1., 1),
                    ((.45, -.02, .29), (.46, -.02, .32), .0, 2),
                    ((.32, .20, .41), (.32, .20, .40), .63, 8),
                ):
                    formula(compiled, current, initial, grip, step)
            except ValueError as exc:
                issue('isolated', str(exc), node=node.id)
        elif node.source:
            issue('contract', '请将表达式放在自定义末端策略模块。', node=node.id)
    for role, message in (
        ('observe', '观测来源'), ('adapt', '动作适配'), ('execute', '仿真控制来源'), ('feedback', '反馈与退出'),
    ):
        if len(roles.get(role, [])) != 1:
            issue('structure', f'当前环境需要恰好一个{message}。')
    if not roles.get('plan'):
        issue('structure', '缺少根据观测生成动作目标的策略。')
    for i, wire in enumerate(graph.edges):
        a, b = nodes.get(wire.source), nodes.get(wire.target)
        if a is None or b is None or a == b:
            issue('structure', '连线引用了不存在或相同的节点。', edge=i)
            continue
        signature = (wire.source, wire.out, wire.target, wire.into, wire.kind)
        if signature in seen_edges:
            issue('structure', '存在重复连线。', edge=i)
            continue
        seen_edges.add(signature)
        source, target = MODULES.get(a.module), MODULES.get(b.module)
        if not source or not target:
            issue('contract', '连线的模块仍缺少运行接口。', edge=i)
            continue
        if wire.kind == 'feedback':
            if (source['role'], wire.out, target['role'], wire.into) != ('feedback', 'again', 'observe', 'continue'):
                issue('contract', '反馈需要从“继续”端口返回观测模块。', edge=i)
            else:
                feedback_links.append(wire)
            continue
        output_type, input_type = source['outputs'].get(wire.out), target['inputs'].get(wire.into)
        if not output_type or output_type != input_type or output_type == LOOP:
            issue('contract', '端口的类型或物理语义不一致。', edge=i)
        elif (wire.target, wire.into) in inputs:
            issue('structure', '一个输入端口只能接收一个来源。', edge=i)
        else:
            inputs[wire.target, wire.into] = (wire.source, wire.out)
    if len(feedback_links) != 1:
        issue('structure', '请设置一条反馈回路和有限执行预算。')
    dependencies = {node: set() for node in nodes}
    for node, ports in required.items():
        for port in ports:
            if (node, port) not in inputs:
                issue('contract', f'必需输入“{port}”尚未连接。', node=node)
            else:
                dependencies[node].add(inputs[node, port][0])
    try:
        order = list(TopologicalSorter({node: sorted(required) for node, required in dependencies.items()}).static_order())
    except CycleError:
        order = []
        issue('structure', '数据连线形成无退出循环，请使用反馈端口。')
    if order and len(roles.get('feedback', [])) == 1:
        used = set()
        upstream = [roles['feedback'][0]]
        while upstream:
            node = upstream.pop()
            if node in used:
                continue
            used.add(node)
            upstream.extend(dependencies[node])
        for node in nodes.keys() - used:
            issue('structure', '该模块没有接入从观测到执行反馈的路径。', node=node)
    return problems, order, inputs


def move_template(delta=.02, *, incremental=False):
    nodes = [
        ('observe', 'observe_rgb', 36, 54, {}),
        ('plan', 'relative_goal', 270, 54, {'dz': delta}),
        ('adapter', 'adapter', 507, 54, {'limit_m': .009 if incremental else .025}),
        ('execute', 'execute', 507, 242, {}),
        ('feedback', 'feedback', 270, 242, {}),
    ]
    edges = [
        ('observe', 'state', 'plan', 'state'),
        ('observe', 'state', 'adapter', 'state'),
        ('plan', 'goal', 'adapter', 'goal'),
        ('adapter', 'pose', 'execute', 'pose'),
        ('execute', 'receipt', 'feedback', 'receipt'),
        ('feedback', 'again', 'observe', 'continue'),
    ]
    if incremental:
        nodes[0] = ('observe', 'observe_goal', 56, 54, {'dz': delta})
        nodes.pop(1)
        edges = [edge for edge in edges if 'plan' not in (edge[0], edge[2])]
        edges.insert(1, ('observe', 'goal', 'adapter', 'goal'))
    return HarnessGraph(
        nodes=[ModuleNode(id=key, module=module, x=x, y=y, params=params)
               for key, module, x, y, params in nodes],
        edges=[Wire(source=a, out=b, target=c, into=d, kind='feedback' if b=='again' else 'data')
               for a, b, c, d in edges],
    )
