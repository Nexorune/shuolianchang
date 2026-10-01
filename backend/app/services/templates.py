from dataclasses import dataclass


@dataclass(frozen=True)
class SceneTemplate:
    questions: tuple[str, ...]
    keywords: tuple[str, ...]
    examples: tuple[str, ...]


TEMPLATES: dict[str, SceneTemplate] = {
    "self_intro": SceneTemplate(
        questions=(
            "先说你是谁，以及这次介绍最希望对方记住什么？",
            "哪一段经历最能证明你的特点？",
            "用一个具体例子说明你做过什么。",
            "最后说清楚你能带来的价值或希望继续聊什么。",
        ),
        keywords=("身份", "相关经历", "具体例子", "价值"),
        examples=(
            "大家好，我是[你的身份]。今天最希望大家记住的是[一个真实特点]。",
            "和这次介绍最相关的一段经历是[真实经历]，它让我学会了[收获]。",
            "举个例子，我曾在[真实场景]中做了[具体行动]，结果是[实际结果]。",
            "如果有机会继续交流，我想聊聊[相关话题]，也希望能带来[真实价值]。",
        ),
    ),
    "work_report": SceneTemplate(
        questions=(
            "先说结论：目前进展和整体状态是什么？",
            "最关键的进展是什么？",
            "有什么风险、原因或需要的支持？",
            "下一步动作和时间点是什么？",
        ),
        keywords=("结论", "进展", "风险", "下一步"),
        examples=(
            "先说结论：目前项目处于[实际状态]，最重要的进展是[已完成的事实]。",
            "这段时间我们完成了[具体工作]，它对[目标]的帮助是[实际影响]。",
            "现在的风险是[真实风险]，原因是[已确认的原因]，需要[具体支持]。",
            "接下来我会先做[下一步动作]，在[实际时间]同步结果。",
        ),
    ),
    "speech": SceneTemplate(
        questions=(
            "先用一个问题、事实或场景抓住听众。",
            "你的核心观点是什么？",
            "用一个例子支持这个观点。",
            "最后回扣主题并给出行动或结尾。",
        ),
        keywords=("听众钩子", "核心观点", "例子", "结尾"),
        examples=(
            "请大家想一想：[与你主题有关的问题]。这正是我今天想讨论的事。",
            "我今天最想表达的观点是[你的真实观点]，因为[主要理由]。",
            "比如在[真实场景]里，[实际发生的事]说明了[你的观点]。",
            "所以我希望大家记住[核心观点]，也可以从[可行的行动]开始。",
        ),
    ),
    "custom": SceneTemplate(
        questions=(
            "先说你最想让听众记住的结论。",
            "为什么这件事重要？",
            "可以补充一个具体例子吗？",
            "接下来希望听众做什么？",
        ),
        keywords=("结论", "原因", "例子", "行动"),
        examples=(
            "我想先说结论：[你最想让听众记住的观点]。",
            "这件事重要，是因为[与你的目标相关的真实原因]。",
            "举个真实例子：[发生了什么]，它说明了[你要表达的意思]。",
            "听完之后，我希望大家可以[具体而可行的下一步]。",
        ),
    ),
}


def build_assist(scenario_type: str, elapsed_seconds: float, target_seconds: int, required_points: list[str]) -> tuple[str, list[str], str]:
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
    return template.questions[index], keywords, template.examples[index]
