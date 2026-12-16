"""从玩家输入推断行为类型（时间轴标签 + 默认耗时兜底）。纯函数、零 Token。

约定：返回值必须落在 TimelineService.DEFAULT_DURATION 的键里，
这样 `resolve_duration` 在玩家没明说时长时能拿到合理的动作默认值。
"""

import re

# 优先级从上到下：越具体的动作越先命中（「走到窗边看雪」算观察，不算移动）
_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("休息", re.compile(r"睡|小睡|小憩|打盹|打个盹|歇|休息|躺下|躺一会|躺会|入眠|午休|趴着")),
    ("住宿", re.compile(r"住店|住一晚|住下|住一宿|开房|订房|要了?一?间|通铺|客房|过夜|投宿")),
    ("用餐", re.compile(r"吃|喝|用餐|进餐|点菜|点餐|面包|热汤|杂菜汤|麦酒|粥|饭")),
    ("交易", re.compile(r"买|卖|付款|付钱|价钱|交易|雇佣|雇|租|定金|尾款|报酬|还价|结账")),
    ("观察", re.compile(r"看|观察|打量|注视|检查|搜|翻看|翻找|环顾|端详|张望|留意")),
    ("交谈", re.compile(r"问|说|聊|谈|喊|叫|答|告诉|打听|请求|开口|回应|低声|道谢")),
    ("等待", re.compile(r"等|守候|候|发呆|坐着|原地")),
    ("长途赶路", re.compile(r"赶路|跋涉|长途|远行|赶车|乘船|骑马")),
    ("短途移动", re.compile(r"走|跑|去|前往|抵达|离开|返回|回到|上楼|下楼|出门|进门|进入|来到|赶到|走向|跑向|出发|挪|推(?:开|门)")),
]

DEFAULT_ACTION_TYPE = "交谈"


def infer_action_type(user_input: str) -> str:
    """从一句话里猜行为类型；认不出就按「交谈」算。"""
    text = (user_input or "").strip()
    if not text:
        return DEFAULT_ACTION_TYPE
    for name, pattern in _RULES:
        if pattern.search(text):
            return name
    return DEFAULT_ACTION_TYPE
