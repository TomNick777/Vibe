"""Expression catalogue and stable bit assignments shared with the device protocol."""

EXPRESSION_CATALOG = (
    ("glance", "左顾右盼", "空闲时左右观察，眼睛水平移动。"),
    ("wink", "俏皮眨眼", "空闲时单眼眨动，作出俏皮回应。"),
    ("curious", "好奇歪头", "空闲时侧看并轻微倾斜双眼。"),
    ("double_blink", "双眨", "空闲时连续眨眼两次。"),
    ("happy", "开心弯眼", "空闲时双眼弯起，表达开心。"),
    ("nod", "轻轻点头", "双眼轻轻上下移动；默认未加入轮播。"),
    ("neutral", "自然待机", "长眼睛自然睁开，轻眨一次后回正。"),
    ("laugh", "忍不住笑", "饱满笑眼，轻轻弹动两次。"),
    ("surprise", "惊喜睁大", "短暂收眼后睁大，再缓慢恢复。"),
    ("drowsy", "困倦慢眨", "双眼慢慢垂下，再费力睁开。"),
    ("sleep", "睡眠呼吸", "闭合双眼，轻微上下起伏。"),
    ("wake", "醒来伸展", "从细缝舒展睁开，再恢复长眼睛。"),
    ("shy", "害羞躲闪", "缩小眼睛，向下避开后悄悄抬起。"),
    ("puzzled", "疑惑不解", "一只眼收窄，另一只保持睁开。"),
    ("shake", "轻轻摇头", "微微收眼，左右摇动后回正。"),
    ("sad", "委屈低落", "内侧上缘下垂，视线轻轻落下。"),
    ("combo", "俏皮组合", "双眨、停顿、单眼眨动、侧看后回正。"),
    ("listen", "认真倾听", "功能候选，仅试播；真实录音状态优先。"),
    ("thinking", "思考处理", "功能候选，仅试播；不新增电脑任务状态映射。"),
    ("waiting", "等待回应", "功能候选，仅试播；半睁眼缓慢抬起再落下。"),
    ("approval", "需要确认", "功能候选，仅试播；不会生成真实确认标记。"),
    ("connected", "连接恢复", "功能候选，仅试播；从低垂眼睁开并轻点一下。"),
    ("fault", "异常困惑", "功能候选，仅试播；错落眼短促摇动。"),
)
DEFAULT_IDLE_MASK = 31
PREVIEW_ONLY = frozenset({"listen", "thinking", "waiting", "approval", "connected", "fault"})
IDLE_EXPRESSIONS = tuple(item for item in EXPRESSION_CATALOG if item[0] not in PREVIEW_ONLY)
ALL_IDLE_MASK = sum(1 << i for i, item in enumerate(EXPRESSION_CATALOG) if item[0] not in PREVIEW_ONLY)
STATE_EXPRESSIONS = (
    ("休眠眯眼", "未连接", "蓝牙断开时显示，伴随轻微呼吸起伏。"),
    ("舒展睁眼", "连接成功", "连接建立后自动睁眼，进入待机。"),
    ("自然眨眼", "正常待机", "约每 4.7 秒眨眼，不受小动作轮播开关影响。"),
    ("绿色聆听", "正在录音", "按住 A 键说话时显示，下方出现录音指示条。"),
    ("紫色思考", "正在处理", "语音处理或有效电脑端处理状态，双眼交替起伏。"),
    ("橙色错落眼", "语音中断", "录音中断或语音异常时显示。"),
    ("红色注视", "等待确认", "仅接受明确且新鲜的电脑端确认标记；当前尚未自动同步桌面确认。"),
    ("触摸眯眼", "触摸屏幕", "触摸反馈；额度详情打开时隐藏眼睛，显示额度。"),
)
