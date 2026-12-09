"""Synthetic declarations shared by composer and CLI regression tests."""


def diagram_slides():
    return [
        {"layout": "process", "title": "实施流程", "steps": [
            {"title": "登记", "icon": "doc", "detail": "确认范围 & <输入>"},
            {"step": "B", "title": "执行", "icon": "flow"},
            {"title": "验证", "icon": "check"},
        ]},
        {"layout": "layers", "title": "治理架构", "layers": [
            {"name": "入口", "items": ["统一会话", "意图识别"], "note": "按场景路由"},
            {"name": "执行", "items": ["能力装配", "运行与恢复"]},
            {"name": "治理", "items": ["授权", "审计"]},
        ]},
        {"layout": "quadrant", "title": "优先级", "x_axis": "投入", "y_axis": "影响",
         "quadrants": [{"title": word, "detail": "适用条件"} for word in ("先做", "规划", "观察", "延后")]},
        {"layout": "funnel", "title": "筛选机制", "stages": [
            {"label": "候选", "value": 20}, {"label": "通过校验", "value": "12 项", "detail": "保留合规项"},
            {"label": "最终复核"},
        ]},
        {"layout": "comparison", "title": "部署方案", "highlight": "right",
         "left": {"heading": "本地", "bullets": ["快速试验", "离线运行"]},
         "right": {"heading": "云端", "bullets": ["统一管理", "跨节点恢复"]}},
        {"layout": "closing", "title": "谢谢", "subtitle": "交流与讨论", "meta": "研发团队"},
    ]
