"""Human-facing task guide; native instructions and success checks remain authoritative.

Source: RoboCasa 1.0.1 composite task classes at the catalog's fixed revision.
These outlines are descriptions, not privileged runtime subtask labels.
"""
CURATED = {
    'MultistepSteaming': ('清洗蔬菜与蒸煮准备', '清洗与烹饪', ['开水', '清洗蔬菜', '关水', '装入锅中', '移锅上灶']),
    'MealPrepStaging': ('多炉灶备餐', '清洗与烹饪', ['摆放锅具', '分配炉灶', '蔬菜入锅', '肉类入锅']),
    'WashFruitColander': ('沥水篮清洗多种水果', '清洗与烹饪', ['沥水篮入池', '逐个收集水果', '装入沥水篮', '开水冲洗']),
    'PrepareCoffee': ('取杯制作咖啡', '饮品与餐点', ['橱柜取杯', '移至咖啡机', '对准出水口', '启动机器']),
    'PackIdenticalLunches': ('分装两份营养午餐', '饮品与餐点', ['识别两类食材', '从冰箱取出', '分装第一份', '分装第二份']),
    'ArrangeBuffetDessert': ('布置自助甜点台', '饮品与餐点', ['冰箱取甜点', '移至餐台', '逐份装盘']),
    'ArrangeUtensilsByType': ('按材质分类收纳餐具', '分类与收纳', ['识别木质与金属', '木匙归入橱柜', '金属餐具归入抽屉']),
    'RestockBowls': ('橱柜补充多只餐碗', '分类与收纳', ['打开橱柜', '逐只取碗', '放入橱柜', '关闭柜门']),
    'StockingBreakfastFoods': ('补充早餐食品', '分类与收纳', ['识别包装食品', '取放第一件', '定位另一橱柜', '取放第二件']),
    'LoadDishwasher': ('装载餐具并关闭洗碗机', '清洁与整理', ['台面取餐具', '装入上层碗篮', '推回碗篮', '关闭机门']),
    'PrepFridgeForCleaning': ('清空冰箱准备清洁', '清洁与整理', ['打开冰箱', '取出水果', '取出蔬菜', '取出肉类', '移至台面']),
    'OrganizeCleaningSupplies': ('取出清洁用品并归整橱柜', '清洁与整理', ['打开橱柜', '取出清洁剂', '放到水槽旁', '关闭橱柜']),
}


def enrich(tasks, scenes):
    for key, (label, category, outline) in CURATED.items():
        task = tasks[key]
        task.update(name=label, guide={'category':category, 'outline':outline, 'recommended':True,
            'description':' → '.join(outline), 'source':'robocasa_composite_task_description'})
        task['task_spec'] = {'recommended_budget': {
            'sim_seconds':max(240, int((task['horizon'] or 4000)/20*1.5)),
            'max_actions':240, 'robot':'PandaOmron'}}
    scenes['robocasa_composite']['name'] = '真实厨房 · 长程任务'
    scenes['robocasa_composite']['description'] = '跨区域移动、物体操作与电器交互，使用真实厨房资产和原生任务判据。'
    scenes['robocasa_composite']['recommended_tasks'] = list(CURATED)
    scenes['robocasa_atomic']['name'] = '真实厨房 · 单项技能'
