"""Run a bounded real-provider end-to-end summary benchmark on synthetic speech.

macOS `say` and `afconvert` are used only to create disposable audio. Every
sample goes through the running application's HTTP API, not a provider mock.
The script deliberately prints metadata rather than transcripts or feedback.
"""

import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import httpx


BASE_URL = "http://127.0.0.1:8000/api/v1"
EXPECTED_MODEL = "whisper-large-v3-turbo + gpt-5.4-mini"
SAMPLES = (
    ("self_intro", "求职自我介绍", "Tingting", 180,
     "大家好，我叫小林，过去主要负责社区活动策划。我擅长把复杂的问题讲清楚，也喜欢和不同团队协作。"
     "最近我独立组织了一次读书交流活动，从邀请嘉宾到现场主持都参与了。希望今天能介绍我的经验，"
     "也期待了解这个岗位最看重的能力。"),
    ("self_intro", "新团队见面", "Flo (中文（中国大陆）)", 175,
     "大家好，我是新加入团队的小周。之前做过用户访谈和产品运营，最喜欢从真实反馈里找到改进方向。"
     "工作之外我常去爬山，也会记录路上的观察。接下来我会先熟悉大家的工作节奏，"
     "如果需要整理访谈材料或者组织讨论，欢迎随时找我。"),
    ("self_intro", "兴趣社群介绍", "Tingting", 195,
     "各位好，我叫阿宁，这是我第一次参加这个表达练习小组。我平时喜欢摄影，也在学习做短视频。"
     "刚开始面对陌生人讲话时我会紧张，所以想练习更自然地介绍自己。"
     "今天我想和大家聊聊，我为什么喜欢记录城市里普通人的故事。"),
    ("work_report", "项目进度汇报", "Eddy (中文（中国大陆）)", 175,
     "我汇报一下项目进展。上周我们完成了三轮访谈，整理出两类主要问题：新用户找不到入口，"
     "老用户觉得反馈时间太长。目前设计稿已经更新，开发团队预计周五完成第一版。"
     "风险是测试样本还不够，接下来我会联系十位用户补充验证，再决定是否扩大范围。"),
    ("work_report", "风险与延期说明", "Tingting", 170,
     "这次迭代的主要功能已经完成，但是上线时间需要往后调整两天。原因是接口联调时发现权限校验不完整。"
     "我们已经补上了检查，还要进行一次回归测试，避免其他用户看到不属于自己的数据。"
     "我建议先不发布，明天下午汇总测试结果，再给大家一个准确的时间。"),
    ("work_report", "跨部门协作汇报", "Flo (中文（中国大陆）)", 185,
     "今天同步一下跨部门合作。内容团队已经准备好首批素材，销售团队提出希望增加行业案例。"
     "目前的问题不是素材数量，而是案例缺少客户确认。下一步我会先请法务核对授权范围，"
     "同时让销售挑选最有代表性的场景，争取本周完成一份可以对外展示的版本。"),
    ("work_report", "简短复盘汇报", "Tingting", 205,
     "我简单复盘这次活动。报名人数比预期多，但是现场签到比较慢，前十分钟排了队。"
     "原因是我们只安排了一个核验入口。好的一面是问答环节参与很积极。"
     "下次我会提前开放线上签到，并安排志愿者引导，让大家能更快进入会场。"),
    ("speech", "活动开场讲话", "Eddy (中文（中国大陆）)", 180,
     "各位朋友，大家下午好。很高兴在这里见到大家。今天的主题是如何把一个小想法变成具体行动。"
     "每个人都可能觉得准备还不够，但真正的改变常常从一次尝试开始。"
     "希望大家在接下来的讨论里分享自己的问题，也倾听别人的经验，带着一个可以马上实践的方法离开。"),
    ("speech", "观点表达演讲", "Tingting", 175,
     "我想谈谈为什么需要给工作留出不被打断的时间。消息提醒能让我们快速回应，"
     "却也容易把一整天切成碎片。我的建议是团队每天安排一段专注时间，"
     "把紧急沟通与普通问题分开处理。这样既不会耽误重要事情，也能让大家有机会完成真正需要思考的任务。"),
    ("speech", "提案结尾发言", "Flo (中文（中国大陆）)", 190,
     "最后我想总结这项提案。我们的目标不是增加一套复杂流程，而是让新人更快获得清楚的指引。"
     "先从一个小团队试点，收集使用过程中的困惑，再调整材料和节奏。"
     "如果大家认可这个方向，希望今天就确定试点负责人，下周一起回顾第一批反馈。谢谢大家。"),
)


@dataclass
class Outcome:
    index: int
    scenario: str
    status: str
    code: str
    seconds: float
    audio_seconds: float
    model_ok: bool
    prompt_ok: bool
    cleanup_ok: bool


def make_audio(folder: Path, index: int, text: str, voice: str, rate: int) -> tuple[Path, float]:
    aiff = folder / f"case-{index:02d}.aiff"
    m4a = folder / f"case-{index:02d}.m4a"
    subprocess.run(["say", "-v", voice, "-r", str(rate), "-o", str(aiff), text],
                   check=True, capture_output=True)
    subprocess.run(["afconvert", str(aiff), "-o", str(m4a), "-f", "m4af", "-d", "aac", "-b", "64000"],
                   check=True, capture_output=True)
    info = subprocess.run(["afinfo", str(m4a)], check=True, capture_output=True, text=True).stdout
    match = re.search(r"estimated duration:\s*([\d.]+)\s*sec", info)
    if match is None:
        raise RuntimeError("Cannot read generated audio duration")
    return m4a, float(match.group(1))


def check_response(response: httpx.Response, expected: int) -> dict:
    payload = response.json()
    if response.status_code != expected:
        code = payload.get("error", {}).get("code", f"HTTP_{response.status_code}")
        raise RuntimeError(f"API_{code}")
    return payload


def run_case(client: httpx.Client, folder: Path, index: int, case: tuple) -> Outcome:
    scenario, title, voice, rate, words = case
    started = time.monotonic()
    practice_id = None
    audio_seconds = 0.0
    status = "failed"
    code = "UNKNOWN"
    model_ok = False
    prompt_ok = False
    cleanup_ok = False
    try:
        audio, audio_seconds = make_audio(folder, index, words, voice, rate)
        practice = check_response(client.post("/practices", json={
            "scenario_type": scenario,
            "title": title,
            "audience": "练习听众",
            "goal": "清楚表达主要信息并给出下一步",
            "target_duration_seconds": 60,
            "required_points": [],
            "assist_mode": "both",
        }), 201)
        practice_id = practice["id"]
        with audio.open("rb") as stream:
            recording = check_response(client.post(
                f"/practices/{practice_id}/recordings",
                files={"file": (audio.name, stream, "audio/mp4")},
                data={"duration_seconds": str(audio_seconds), "retain_audio": "false", "metrics_json": "{}"},
            ), 201)
        job = check_response(client.post(f"/recordings/{recording['id']}/analysis-jobs"), 202)
        job_id = job["id"]
        deadline = time.monotonic() + 150
        while job["status"] in ("queued", "processing") and time.monotonic() < deadline:
            time.sleep(0.5)
            job = check_response(client.get(f"/analysis-jobs/{job_id}"), 200)
        if job["status"] != "completed":
            code = job.get("error_code") or job["status"].upper()
        else:
            feedback = check_response(client.get(f"/feedback/{job['feedback_id']}"), 200)
            content = feedback["content"]
            model_ok = feedback["model"] == EXPECTED_MODEL
            prompt_ok = feedback["prompt_version"] == "feedback_v2"
            valid = (
                bool(feedback["transcript"])
                and bool(content["summary"].strip())
                and bool(content["strengths"])
                and bool(content["improvements"])
                and bool(content["next_practice"].strip())
                and model_ok and prompt_ok
            )
            status = "passed" if valid else "failed"
            code = "OK" if valid else "INCOMPLETE_FEEDBACK"
    except (httpx.HTTPError, ValueError, KeyError, RuntimeError, subprocess.CalledProcessError) as exc:
        code = str(exc) if isinstance(exc, RuntimeError) and str(exc).startswith("API_") else type(exc).__name__
    finally:
        if practice_id:
            try:
                cleanup = client.delete(f"/practices/{practice_id}", params={"confirm": "true"})
                cleanup_ok = cleanup.status_code == 204
            except httpx.HTTPError:
                cleanup_ok = False
    return Outcome(index, scenario, status, code, round(time.monotonic() - started, 2),
                   round(audio_seconds, 2), model_ok, prompt_ok, cleanup_ok)


def main() -> None:
    health = httpx.get(BASE_URL + "/health", timeout=5).json()
    if health.get("analysis_provider") != "aihubmix" or not health.get("provider_ready"):
        raise RuntimeError("Expected ready AIHubMix provider")
    with tempfile.TemporaryDirectory(prefix="expression-summary-benchmark-") as temporary:
        with httpx.Client(base_url=BASE_URL, headers={"X-Client-Id": str(uuid4())}, timeout=180) as client:
            results = []
            for index, case in enumerate(SAMPLES, start=1):
                result = run_case(client, Path(temporary), index, case)
                results.append(result)
                print(f"{result.index:02d} {result.scenario:12} {result.status:6} "
                      f"{result.code:25} audio={result.audio_seconds:5.1f}s "
                      f"elapsed={result.seconds:5.1f}s model={result.model_ok} "
                      f"prompt={result.prompt_ok} cleanup={result.cleanup_ok}", flush=True)
            successes = sum(result.status == "passed" for result in results)
            print(f"FINAL {successes}/{len(results)} = {successes / len(results):.0%}", flush=True)


if __name__ == "__main__":
    main()
