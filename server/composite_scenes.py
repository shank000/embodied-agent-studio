"""TierAct's own long-horizon tasks, with evaluator-only physical predicates.

These are not RoboDojo/RoboCasa assets or official benchmark scores. Geometry
is generated locally, and all successes require measured physics and release.
"""
from copy import deepcopy
import xml.etree.ElementTree as ET
import numpy as np


def stage(key, label, after=(), retain=False):
    return dict(id=key, label=label, after=list(after), hold_s=.3, retain=retain)


GRAPHS = {
    'spatial_swap': {
        'version': 'spatial-swap-v1',
        'recommended_budget': {'sim_seconds': 240, 'max_actions': 140},
        'stages': [stage('buffered', '红块移到中转区', retain=True),
                   stage('blue_placed', '蓝块移到左侧目标区', ['buffered']),
                   stage('red_placed', '红块移到右侧目标区', ['blue_placed']),
                   stage('withdrawn', '松手并撤离', ['blue_placed', 'red_placed'])],
        'rules': ['先借助中转区腾出位置，再交换红蓝块。', '黄色方块保持原位，水平移动不超过3厘米（随场景缩放）。'],
    },
    'drawer_store': {
        'version': 'drawer-store-v1',
        'recommended_budget': {'sim_seconds': 300, 'max_actions': 180},
        'stages': [stage('opened', '拉开抽屉', retain=True),
                   stage('loaded', '红块放入抽屉并松手', ['opened']),
                   stage('closed', '保留物品并关好抽屉', ['loaded']),
                   stage('withdrawn', '撤离并保持稳定', ['loaded', 'closed'])],
        'rules': ['先拉开抽屉超过16厘米，再放入红块。', '关至2厘米以内，红块始终留在抽屉里；阈值随场景缩放。'],
    },
    'stack_and_sort': {
        'version': 'stack-and-sort-v1',
        'recommended_budget': {'sim_seconds': 240, 'max_actions': 140},
        'stages': [stage('sorted', '黄块归入绿盒'),
                   stage('stacked', '红块叠放在蓝块上', ['sorted']),
                   stage('withdrawn', '松手撤离并保持成果', ['sorted', 'stacked'])],
        'rules': ['先归置黄块，再完成红蓝堆叠。', '蓝块须留在桌面，所有物体稳定且脱离机械臂接触。'],
    },
}
SCENES = {
    'rearrangement': {'name': '空间重排 · 中转交换', 'description': '使用中转区完成物体换位，同时保护非目标物体。', 'tasks': ['spatial_swap']},
    'storage': {'name': '家务收纳 · 抽屉装载', 'description': '打开抽屉、放入物品、关闭并撤离，连续验证收纳结果。', 'tasks': ['drawer_store']},
    'stack_sort': {'name': '整理装配 · 分拣堆叠', 'description': '结合分类收纳与精细堆叠，检验多步规划和成果保持。', 'tasks': ['stack_and_sort']},
}
TASKS = {
    'spatial_swap': {'name': '借助中转区交换红蓝块', 'instruction': '先将红块移到后方灰色中转区并松手，再把蓝块放到左侧蓝色目标区，最后把红块放到右侧红色目标区。完成后松手并移开机械臂，不要移动黄色方块。'},
    'drawer_store': {'name': '开抽屉、收纳红块并关好', 'instruction': '拉开抽屉超过16厘米，将红块放进抽屉前半部并松手，再把抽屉关至2厘米以内。红块须留在抽屉里，完成后松手并移开机械臂。距离随工作台缩放。'},
    'stack_and_sort': {'name': '黄块归箱与红蓝堆叠', 'instruction': '先把黄色方块放入绿色收纳盒并松手，再把红色方块叠放在蓝色方块上。蓝块留在桌面，完成后松手并移开机械臂，保持收纳和堆叠结果。'},
}
for key, task in TASKS.items():
    task['task_spec'] = deepcopy(GRAPHS[key])
    task['criterion'] = '按顺序完成各阶段，每阶段保持0.3秒；最终物理状态持续满足0.3秒。'
    task['provenance'] = 'tieract_custom'
for scene in SCENES.values():
    scene.update(complexity='composite', provenance='tieract_custom')


def add_markers(world, scale):
    # Visual-only markers do not modify contacts or placement sampling.
    for name, xy, color in [('swap_left', [.40, -.22], '.20 .43 .67 .28'),
                             ('swap_right', [.55, -.12], '.78 .26 .21 .28'),
                             ('swap_buffer', [.43, .13], '.45 .48 .55 .22')]:
        ET.SubElement(world, 'geom', name=name, type='box',
                      size=' '.join(str(v*scale) for v in [.055, .055, .0005]),
                      pos=' '.join(str(v*scale) for v in [*xy, .0006]),
                      rgba=color, contype='0', conaffinity='0', group='1')


def evaluate(evaluator, sim, check, finite):
    """No actor access: success comes from geometry, velocity and contacts."""
    data, model, scale = sim.data, sim.model, evaluator.scale
    graph = evaluator.graph
    def position(name): return data.body('block_'+name).xpos
    def half(name):
        g = data.geom('block_'+name+'_geom')
        return np.abs(g.xmat.reshape(3, 3)) @ model.geom('block_'+name+'_geom').size
    def stable(name):
        joint = model.joint('block_'+name+'_joint')
        address = int(joint.dofadr[0])
        return (np.linalg.norm(data.qvel[address:address+3]) < .03*scale
                and np.linalg.norm(data.qvel[address+3:address+6]) < .5
                and not evaluator.touches_robot(sim, 'block_'+name))
    def on_pad(name, target):
        p, h = position(name), half(name)
        center = data.geom(target).xpos
        return bool(np.all(np.abs(p[:2]-center[:2])+h[:2] < .055*scale)
                    and abs(p[2]-h[2]) < .005*scale and stable(name))
    def in_box(name):
        p, h = position(name), half(name)
        center = data.geom('tray_base').xpos
        return bool(np.all(np.abs(p[:2]-center[:2])+h[:2] < np.array([.142, .152])*scale)
                    and abs(p[2]-h[2]-.015*scale) < .006*scale and stable(name))
    def clear(names, handle=False):
        targets = [position(name) for name in names]
        if handle: targets.append(data.geom('drawer_handle').xpos)
        return all(np.linalg.norm(data.site_xpos[robot['site_id']]-target) > .08*scale
                   for robot in sim.robots.values() for target in targets)
    violation = None if finite else '物理状态数值无效'
    values = {}
    if evaluator.task_id == 'spatial_swap':
        displacement = float(np.linalg.norm(position('yellow')[:2]-evaluator.initial_yellow_xy))
        if displacement > .03*scale: violation = '黄色非目标物体水平位移超限'
        predicates = {'buffered': on_pad('red', 'swap_buffer'),
                      'blue_placed': on_pad('blue', 'swap_left'),
                      'red_placed': on_pad('red', 'swap_right'),
                      'withdrawn': clear(('red', 'blue'))}
        values['yellow_displacement_m'] = displacement
    elif evaluator.task_id == 'drawer_store':
        opening = float(data.joint('drawer_slide').qpos[0])
        velocity = abs(float(data.joint('drawer_slide').qvel[0]))
        p, h = position('red'), half('red')
        bottom = data.geom('drawer_bottom').xpos
        contained = bool(np.all(np.abs(p[:2]-bottom[:2])+h[:2] < .127*scale)
                         and abs(p[2]-h[2]-(bottom[2]+.008*scale)) < .006*scale)
        # Once loaded, closing must retain the object, not require the drawer
        # to remain open. Releasing again is required if the item is disturbed.
        first_load = graph.stages['loaded']['ever_achieved'] or opening > .16*scale
        predicates = {'opened': opening > .16*scale and velocity < .03*scale,
                      'loaded': contained and stable('red') and first_load,
                      'closed': -.002*scale <= opening < .02*scale and velocity < .03*scale,
                      'withdrawn': clear(('red',), handle=True) and not evaluator.touches_robot(sim, 'drawer')}
        if not -.002*scale <= opening <= .202*scale: violation = '抽屉偏离滑轨行程'
        values.update(drawer_open_m=opening, object_contained=contained)
    else:
        red, blue = position('red'), position('blue')
        stacked = bool(np.linalg.norm(red[:2]-blue[:2]) < .012*scale
                       and abs(red[2]-blue[2]-.048*scale) < .006*scale
                       and abs(blue[2]-half('blue')[2]) < .005*scale
                       and stable('red') and stable('blue'))
        predicates = {'sorted': in_box('yellow'), 'stacked': stacked,
                      'withdrawn': clear(('red', 'blue', 'yellow'))}
        values['stack_alignment_m'] = float(np.linalg.norm(red[:2]-blue[:2]))
    graph.update(data.time, predicates, violation)
    result = graph.snapshot()
    for key, value in predicates.items():
        # A retained stage is historical, so its instantaneous predicate is
        # diagnostic data rather than a final-state success requirement.
        values[key] = bool(value)
    check('task_graph_complete', '全部操作阶段完成且最终状态有效', result['complete'], True, result['complete'])
    check('task_rules', '任务约束满足', not result['terminal_failure'], True, not result['terminal_failure'])
    return result['potential'], values
