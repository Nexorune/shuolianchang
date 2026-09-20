from dataclasses import dataclass


@dataclass(frozen=True)
class SceneTemplate:
    questions: tuple[str, ...]
    keywords: tuple[str, ...]


TEMPLATES: dict[str, SceneTemplate] = {
    "self_intro": SceneTemplate(
        questions=(
            "先说你是谁，以及这次介绍最希望对方记住什么？",
            "哪一段经历最能证明你的特点？",
            "用一个具体例子说明你做过什么。",
            "最后说清楚你能带来的价值或希望继续聊什么。",
        ),
        keywords=("身份", "相关经历", "具体例子", "价值"),
    ),
    "work_report": SceneTemplate(
        questions=(
            "先说结论：目前进展和整体状态是什么？",
            "最关键的进展是什么？",
            "有什么风险、原因或需要的支持？",
            "下一步动作和时间点是什么？",
        ),
        keywords=("结论", "进展", "风险", "下一步"),
    ),
    "speech": SceneTemplate(
        questions=(
            "先用一个问题、事实或场景抓住听众。",
            "你的核心观点是什么？",
            "用一个例子支持这个观点。",
            "最后回扣主题并给出行动或结尾。",
        ),
        keywords=("听众钩子", "核心观点", "例子", "结尾"),
    ),
    "custom": SceneTemplate(
        questions=(
            "先说你最想让听众记住的结论。",
            "为什么这件事重要？",
            "可以补充一个具体例子吗？",
            "接下来希望听众做什么？",
        ),
        keywords=("结论", "原因", "例子", "行动"),
    ),
}


def build_assist(scenario_type: str, elapsed_seconds: float, target_seconds: int, required_points: list[str]) -> tuple[str, list[str]]:
    template = TEMPLATES.get(scenario_type, TEMPLATES["custom"])
    progress = min(max(elapsed_seconds / max(target_seconds, 1), 0), 0.999)
    index = min(int(progress * len(template.questions)), len(template.questions) - 1)
    required_keywords = [item[:12] for item in required_points if item.strip()]
    combined = required_keywords + list(template.keywords[index:]) + list(template.keywords[:index])
    keywords: list[str] = []
    for item in combined:
        if item not in keywords:
            keywords.append(item)
        if len(keywords) == 3:
            break
    return template.questions[index], keywords
