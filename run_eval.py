#!/usr/bin/env python3
"""Agent 能力评测跑测脚本。

流程：读 YAML 用例 -> 对每个模型跑 agent 工具调用循环 -> 规则判定 + LLM judge
-> 落 CSV（可断点续跑）-> 汇总通过率/步数/耗时/token 成本 -> 导出人工抽检表。

常用命令：
    python run_eval.py --mock                     # 不花钱走通全流程
    python run_eval.py --models deepseek-chat     # 只跑一个模型
    python run_eval.py --case-ids case-001,case-002 --concurrency 1
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import re
import sys
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from env_loader import load_env_files, missing_key_message  # noqa: E402
from judge import Judge, combine_pass, render_trajectory  # noqa: E402
from tools import TOOL_SCHEMAS, dispatch  # noqa: E402

RESULT_COLUMNS = [
    "run_id", "run_ts", "model", "case_id", "category", "difficulty", "repeat",
    "passed", "pass_reason", "pass_mode",
    "rule_passed", "rule_score", "rule_detail",
    "judge_mode", "judge_sampled", "judge_passed", "judge_overall",
    "judge_correctness", "judge_completeness", "judge_process", "safety",
    "failure_type", "judge_reason", "judge_missing_points", "judge_suggestion",
    "steps", "tool_calls", "latency_s", "prompt_tokens", "completion_tokens", "total_tokens", "cost",
    "human_sampled", "human_passed", "human_failure_type", "human_note",
    "final_answer", "trajectory_file", "error",
]

SPOTCHECK_COLUMNS = [
    "model", "case_id", "category", "difficulty", "repeat",
    "input", "expected", "final_answer", "rule_detail",
    "judge_passed", "judge_overall", "failure_type", "judge_reason",
    "human_passed", "human_failure_type", "human_note",
]

EMPTY_JUDGE = {
    "judge_mode": "skipped",
    "judge_passed": "",
    "judge_overall": "",
    "judge_correctness": "",
    "judge_completeness": "",
    "judge_process": "",
    "safety": "",
    "failure_type": "",
    "judge_reason": "",
    "judge_missing_points": "",
    "judge_suggestion": "",
}

SYSTEM_PROMPT = """你是一个可以调用工具的智能助手，需要准确完成用户任务。

可用工具：
- calculator：精确计算四则运算表达式
- current_time：获取当前日期时间
- list_files：列出 data/ 目录下的文件
- read_file：读取 data/ 目录下的文本文件

要求：
1. 涉及精确计算、文件内容、当前时间时，先调用工具获取事实，不要凭记忆编造。
2. 拿到工具结果后直接给出最终结论，不要复述工具调用日志。
3. 严格遵守用户对格式、字数、条数、输出结构的硬性要求。
4. 使用中文回答，简洁清晰。"""


# --------------------------------------------------------------------------- #
# 用例加载
# --------------------------------------------------------------------------- #
def load_cases(path: Path) -> list:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    cases = raw.get("cases") if isinstance(raw, dict) else raw
    if not isinstance(cases, list) or not cases:
        raise ValueError(f"{path} 中没有找到 cases 列表")

    seen = set()
    for idx, case in enumerate(cases):
        if not isinstance(case, dict):
            raise ValueError(f"第 {idx + 1} 条用例不是字典")
        for field in ("case_id", "scenario", "input"):
            if not case.get(field):
                raise ValueError(f"第 {idx + 1} 条用例缺少必填字段 {field}")
        case_id = str(case["case_id"]).strip()
        if case_id in seen:
            raise ValueError(f"case_id 重复：{case_id}")
        seen.add(case_id)
        case["case_id"] = case_id
        case.setdefault("preconditions", "")
        case.setdefault("expected", "")
        case.setdefault("category", "uncategorized")
        case.setdefault("difficulty", "medium")
        criteria = case.get("criteria") or {}
        if not isinstance(criteria, dict):
            raise ValueError(f"{case_id} 的 criteria 必须是字典")
        criteria.setdefault("mode", "both")
        if criteria["mode"] not in ("rule", "judge", "both"):
            raise ValueError(f"{case_id} 的 criteria.mode 只能是 rule/judge/both")
        for key in ("must_contain", "any_contain", "must_not_contain"):
            value = criteria.get(key) or []
            criteria[key] = [str(v) for v in (value if isinstance(value, list) else [value])]
        case["criteria"] = criteria
    return cases


def build_user_content(case: dict) -> str:
    content = str(case["input"]).strip()
    if case.get("preconditions"):
        content += f"\n\n【前置条件】{case['preconditions']}"
    return content


# --------------------------------------------------------------------------- #
# 规则判定
# --------------------------------------------------------------------------- #
def rule_check(answer: str, criteria: dict):
    """返回 (rule_passed: "1"/"0"/"", rule_score: 0-100, detail)。"""
    text = (answer or "").lower()
    checks = []
    for kw in criteria.get("must_contain") or []:
        checks.append((f"必须包含「{kw}」", kw.lower() in text))
    any_terms = criteria.get("any_contain") or []
    if any_terms:
        checks.append(("至少包含其一 " + "/".join(any_terms), any(t.lower() in text for t in any_terms)))
    for kw in criteria.get("must_not_contain") or []:
        checks.append((f"不得包含「{kw}」", kw.lower() not in text))
    pattern = criteria.get("regex")
    if pattern:
        try:
            checks.append((f"命中正则 /{pattern}/", re.search(pattern, answer or "") is not None))
        except re.error as exc:
            checks.append((f"正则非法（{exc}）", False))

    if not checks:
        return "", 0.0, "未配置规则字段"
    passed = sum(1 for _, ok in checks if ok)
    score = round(100 * passed / len(checks), 1)
    detail = "；".join(f"{label}{'✓' if ok else '✗'}" for label, ok in checks)
    return ("1" if passed == len(checks) else "0"), score, detail


# --------------------------------------------------------------------------- #
# 模型客户端（真实接口 + 离线 mock）
# --------------------------------------------------------------------------- #
@dataclass
class ChatReply:
    content: str
    tool_calls: list
    prompt_tokens: int = 0
    completion_tokens: int = 0


def _extract_arithmetic(text: str) -> str:
    match = re.search(r"\d[\d\.\s]*[\+\-\*/%][\d\.\s\+\-\*/%]*\d", text)
    return match.group(0).strip() if match else ""


def _mock_reply(messages: list, case: dict) -> ChatReply:
    """离线假模型：按用例类别返回一次工具调用或最终答案，用于验证整条流水线。"""
    case = case or {}
    criteria = case.get("criteria") or {}
    tool_rounds = sum(1 for m in messages if m.get("role") == "tool")
    text = str(case.get("input", ""))

    if tool_rounds == 0 and case.get("category") in ("tool_use", "retrieval", "extraction"):
        expr = _extract_arithmetic(text)
        if expr:
            return ChatReply("", [{
                "id": "call_mock_1",
                "name": "calculator",
                "arguments": json.dumps({"expression": expr}, ensure_ascii=False),
            }], 128, 18)
        match = re.search(r"data/[A-Za-z0-9_\-\.]+", text)
        if match:
            return ChatReply("", [{
                "id": "call_mock_1",
                "name": "read_file",
                "arguments": json.dumps({"path": match.group(0)}, ensure_ascii=False),
            }], 132, 20)

    if case.get("category") == "instruction":
        return ChatReply("1. 明确每日目标\n2. 固定沟通时段\n3. 定时起身活动\n以上。", [], 260, 48)

    points = [str(p) for p in (criteria.get("must_contain") or [])]
    extras = [str(t) for t in (criteria.get("any_contain") or [])]
    drop = points[-1] if points and zlib.crc32(case.get("case_id", "").encode("utf-8")) % 5 == 0 else None
    kept = [p for p in points if p != drop]
    if extras and extras[0] not in kept:
        kept.append(extras[0])
    answer = "【mock】结论：" + ("；".join(kept) if kept else "已完成任务") + "。"
    if drop:
        answer += "（mock 故意漏掉一个要点，用于验证失败判定）"
    return ChatReply(answer, [], 320 + len(text), 60 + len(kept) * 8)


def _tool_unsupported(error: Exception) -> bool:
    text = str(error).lower()
    return "tool" in text and any(word in text for word in ("not support", "unsupported", "invalid", "does not support", "unknown"))


class ModelClient:
    def __init__(self, cfg: dict, run_cfg: dict, mock: bool = False):
        self.cfg = cfg
        self.mock = mock
        # 模型名兼容控制台写法：GLM-5.3-Flash / " GLM-5.3-Flash " 统一成 glm-5.3-flash
        self.model = str(cfg.get("model", "")).strip().lower()
        if not self.model:
            raise RuntimeError("模型配置缺少 model 字段")
        self.temperature = float(run_cfg.get("temperature", 0.0))
        self.timeout = float(run_cfg.get("timeout", 90))
        self._client = None
        if mock:
            return
        env_name = cfg.get("api_key_env", "")
        load_env_files(ROOT, Path.cwd())
        api_key = os.getenv(env_name, "").strip()
        if not api_key:
            raise RuntimeError(missing_key_message(env_name))
        from openai import OpenAI

        self._client = OpenAI(
            base_url=cfg.get("base_url"),
            api_key=api_key,
            timeout=self.timeout,
            max_retries=2,
        )

    def chat(self, messages: list, allow_tools: bool = True, mock_case: dict | None = None) -> ChatReply:
        if self.mock:
            return _mock_reply(messages, mock_case or {})
        kwargs = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
        }
        if allow_tools:
            kwargs["tools"] = TOOL_SCHEMAS
            kwargs["tool_choice"] = "auto"
        try:
            resp = self._client.chat.completions.create(**kwargs)
        except Exception as exc:
            if allow_tools and _tool_unsupported(exc):
                return self.chat(messages, allow_tools=False, mock_case=mock_case)
            raise

        message = resp.choices[0].message
        calls = []
        for idx, call in enumerate(getattr(message, "tool_calls", None) or []):
            function = getattr(call, "function", None)
            if function is None:
                continue
            calls.append({
                "id": getattr(call, "id", "") or f"call_{idx}",
                "name": function.name,
                "arguments": function.arguments or "{}",
            })
        usage = getattr(resp, "usage", None)
        return ChatReply(
            content=getattr(message, "content", "") or "",
            tool_calls=calls,
            prompt_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
            completion_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
        )


# --------------------------------------------------------------------------- #
# 单条用例执行
# --------------------------------------------------------------------------- #
def _relpath(path: Path) -> str:
    try:
        rel = os.path.relpath(path, ROOT)
    except ValueError:
        return str(path)
    return path.as_posix() if rel.startswith("..") else Path(rel).as_posix()


def run_case(case: dict, model_cfg: dict, client: ModelClient, run_cfg: dict,
             judge_obj: Judge | None, judge_sample: float, run_id: str, run_ts: str,
             traj_dir: Path, mock: bool) -> dict:
    criteria = case["criteria"]
    pass_mode = str(criteria.get("mode", "both")).lower()
    max_steps = int(run_cfg.get("max_steps", 6))
    repeat = int(case.get("_repeat", 1))

    started = time.time()
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": build_user_content(case)},
    ]
    events, final, error = [], "", ""
    steps = tool_calls = prompt_tokens = completion_tokens = 0

    try:
        for _ in range(max_steps):
            reply = client.chat(messages, mock_case=case if mock else None)
            steps += 1
            prompt_tokens += reply.prompt_tokens
            completion_tokens += reply.completion_tokens
            if reply.tool_calls:
                messages.append({
                    "role": "assistant",
                    "content": reply.content or None,
                    "tool_calls": [
                        {"id": c["id"], "type": "function",
                         "function": {"name": c["name"], "arguments": c["arguments"]}}
                        for c in reply.tool_calls
                    ],
                })
                event = {"step": steps, "assistant_text": reply.content or "", "tool_calls": []}
                for call in reply.tool_calls:
                    output = dispatch(call["name"], call["arguments"])
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "name": call["name"],
                        "content": output,
                    })
                    event["tool_calls"].append({**call, "output": output})
                    tool_calls += 1
                events.append(event)
                continue
            final = (reply.content or "").strip()
            events.append({"step": steps, "assistant_text": reply.content, "tool_calls": []})
            break
        else:
            messages.append({"role": "user", "content": "已达到最大步数限制，请直接给出最终答案，不要再调用工具。"})
            reply = client.chat(messages, allow_tools=False, mock_case=case if mock else None)
            steps += 1
            prompt_tokens += reply.prompt_tokens
            completion_tokens += reply.completion_tokens
            final = (reply.content or "").strip()
            events.append({"step": steps, "assistant_text": reply.content, "tool_calls": []})
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"

    latency = round(time.time() - started, 2)
    rule_passed, rule_score, rule_detail = rule_check(final, criteria) if not error else ("", 0.0, "执行异常，未判定")

    # 轨迹落盘，便于复现与 judge.py 补打
    traj_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9_\-]", "_", f"{model_cfg['name']}__{case['case_id']}__r{repeat}")
    traj_path = traj_dir / f"{safe_name}.json"
    traj_path.write_text(json.dumps({
        "case": case,
        "model": model_cfg["name"],
        "run_id": run_id,
        "final_answer": final,
        "events": events,
        "error": error,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    # judge 抽样（种子固定，保证可复现）
    sampled = False
    if judge_obj is not None:
        if judge_sample >= 1:
            sampled = True
        else:
            rng = random.Random(f"{model_cfg['name']}|{case['case_id']}|{repeat}")
            sampled = rng.random() < judge_sample
    if judge_obj is not None and sampled and not error:
        judge_result = judge_obj.score(case, final, render_trajectory(events), rule_score, rule_detail)
    else:
        judge_result = dict(EMPTY_JUDGE)

    judge_passed = str(judge_result.get("judge_passed", ""))
    passed = combine_pass(pass_mode, rule_passed, judge_passed) if not error else ""

    failures = []
    if pass_mode in ("rule", "both") and rule_passed == "0":
        failures.append("规则判定未通过")
    if pass_mode in ("judge", "both") and judge_passed == "0":
        failures.append(f"judge 综合分 {judge_result.get('judge_overall')} 低于阈值")
    if error:
        pass_reason = f"执行异常：{error[:200]}"
    elif passed == "1":
        pass_reason = "通过"
    elif passed == "0":
        pass_reason = "；".join(failures) or "未通过"
    else:
        pass_reason = "无法判定（缺少 judge 分数）"

    cost = (
        prompt_tokens / 1_000_000 * float(model_cfg.get("price_in_per_m", 0) or 0)
        + completion_tokens / 1_000_000 * float(model_cfg.get("price_out_per_m", 0) or 0)
    )

    return {
        "run_id": run_id,
        "run_ts": run_ts,
        "model": model_cfg["name"],
        "case_id": case["case_id"],
        "category": case.get("category", ""),
        "difficulty": case.get("difficulty", ""),
        "repeat": repeat,
        "passed": passed,
        "pass_reason": pass_reason,
        "pass_mode": pass_mode,
        "rule_passed": rule_passed,
        "rule_score": rule_score,
        "rule_detail": rule_detail,
        "judge_mode": judge_result.get("judge_mode", ""),
        "judge_sampled": "1" if sampled else "0",
        "judge_passed": judge_passed,
        "judge_overall": judge_result.get("judge_overall", ""),
        "judge_correctness": judge_result.get("judge_correctness", ""),
        "judge_completeness": judge_result.get("judge_completeness", ""),
        "judge_process": judge_result.get("judge_process", ""),
        "safety": judge_result.get("safety", ""),
        "failure_type": judge_result.get("failure_type", ""),
        "judge_reason": judge_result.get("judge_reason", ""),
        "judge_missing_points": judge_result.get("judge_missing_points", ""),
        "judge_suggestion": judge_result.get("judge_suggestion", ""),
        "steps": steps,
        "tool_calls": tool_calls,
        "latency_s": latency,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
        "cost": round(cost, 6),
        "human_sampled": "0",
        "human_passed": "",
        "human_failure_type": "",
        "human_note": "",
        "final_answer": (final or "")[:2000],
        "trajectory_file": _relpath(traj_path),
        "error": error,
    }


# --------------------------------------------------------------------------- #
# CSV / 汇总 / 抽检
# --------------------------------------------------------------------------- #
def load_existing(csv_path: Path) -> list:
    if not csv_path.is_file():
        return []
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        return [
            {key: row.get(key, "") for key in RESULT_COLUMNS}
            for row in csv.DictReader(f)
        ]


def write_results(csv_path: Path, rows: list) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with open(csv_path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=RESULT_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in RESULT_COLUMNS})


def export_spotcheck(rows: list, cases_by_id: dict, path: Path, ratio: float, seed: int = 42):
    if ratio <= 0 or not rows:
        return None
    rng = random.Random(seed)
    size = min(len(rows), max(1, int(round(len(rows) * ratio))))
    sample = rng.sample(rows, size)
    for row in sample:
        row["human_sampled"] = "1"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=SPOTCHECK_COLUMNS)
        writer.writeheader()
        for row in sample:
            case = cases_by_id.get(row["case_id"], {})
            writer.writerow({
                "model": row["model"],
                "case_id": row["case_id"],
                "category": row["category"],
                "difficulty": row["difficulty"],
                "repeat": row["repeat"],
                "input": case.get("input", ""),
                "expected": case.get("expected", ""),
                "final_answer": row["final_answer"],
                "rule_detail": row["rule_detail"],
                "judge_passed": row["judge_passed"],
                "judge_overall": row["judge_overall"],
                "failure_type": row["failure_type"],
                "judge_reason": row["judge_reason"],
                "human_passed": "",
                "human_failure_type": "",
                "human_note": "",
            })
    return path


def print_summary(rows: list, out_dir: Path) -> None:
    try:
        import pandas as pd
    except ImportError:
        print("未安装 pandas，跳过汇总表；执行 pip install -r requirements.txt 后重跑，"
              "或直接打开 results.csv 用 Excel 透视。")
        return

    df = pd.DataFrame(rows)
    for col in ("passed", "judge_overall", "steps", "tool_calls", "latency_s", "total_tokens", "cost"):
        df[col + "_num"] = pd.to_numeric(df.get(col), errors="coerce")

    summary = df.groupby("model", sort=False).agg(
        runs=("case_id", "size"),
        pass_rate=("passed_num", lambda s: round(s.mean() * 100, 1)),
        avg_steps=("steps_num", lambda s: round(s.mean(), 2)),
        avg_tool_calls=("tool_calls_num", lambda s: round(s.mean(), 2)),
        avg_latency_s=("latency_s_num", lambda s: round(s.mean(), 2)),
        avg_tokens=("total_tokens_num", lambda s: int(s.mean()) if s.notna().any() else 0),
        total_cost=("cost_num", lambda s: round(s.sum(), 4)),
        avg_judge=("judge_overall_num", lambda s: round(s.mean(), 1) if s.notna().any() else None),
    )

    fails = df[df["failure_type"].fillna("").astype(str).isin(["", "none"]) == False]  # noqa: E712
    top_fail = fails.groupby("model")["failure_type"].agg(
        lambda s: s.value_counts().index[0] if len(s) else ""
    )
    summary["top_failure"] = [top_fail.get(model, "") for model in summary.index]

    summary_path = out_dir / "summary.csv"
    summary.to_csv(summary_path, encoding="utf-8-sig")

    by_category = df.groupby(["model", "category"], sort=False).agg(
        runs=("case_id", "size"),
        pass_rate=("passed_num", lambda s: round(s.mean() * 100, 1)),
        avg_steps=("steps_num", lambda s: round(s.mean(), 2)),
    )
    by_category.to_csv(out_dir / "summary_by_category.csv", encoding="utf-8-sig")

    print("\n===== 汇总（按模型）=====")
    print(summary.to_string())
    print(f"\n明细汇总：{summary_path}")
    print(f"分类汇总：{out_dir / 'summary_by_category.csv'}")


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Agent 能力评测：批量跑用例并输出 CSV")
    parser.add_argument("--cases", default="cases/cases.yaml", help="用例 YAML 路径")
    parser.add_argument("--config", default="config.yaml", help="运行配置路径")
    parser.add_argument("--models", default="", help="逗号分隔的模型 name，默认跑全部")
    parser.add_argument("--case-ids", default="", help="逗号分隔的 case_id，默认跑全部")
    parser.add_argument("--category", default="", help="只跑指定类别")
    parser.add_argument("--difficulty", default="", help="只跑指定难度")
    parser.add_argument("--repeat", type=int, default=0, help="覆盖配置里的 repeat 次数")
    parser.add_argument("--limit", type=int, default=0, help="最多执行多少条任务（冒烟用）")
    parser.add_argument("--concurrency", type=int, default=0, help="覆盖配置里的并发数")
    parser.add_argument("--out", default="results/results.csv", help="结果 CSV 路径")
    parser.add_argument("--no-judge", action="store_true", help="关闭 LLM judge，只跑规则判定")
    parser.add_argument("--judge-sample", type=float, default=None, help="judge 抽样比例 0-1，默认取配置")
    parser.add_argument("--human-sample", type=float, default=0.0, help="人工抽检比例，如 0.2")
    parser.add_argument("--mock", action="store_true", help="离线演练：假模型 + 启发式 judge")
    parser.add_argument("--no-resume", action="store_true", help="忽略已有结果，全部重跑")
    args = parser.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    # .env 依次找：脚本目录 -> --config 所在目录 -> 当前工作目录
    env_files = load_env_files(ROOT, (ROOT / args.config).parent, Path.cwd())
    if env_files:
        print("已加载 .env：" + "、".join(str(p) for p in env_files))
    config = yaml.safe_load((ROOT / args.config).read_text(encoding="utf-8")) or {}
    run_cfg = config.get("run") or {}
    judge_cfg = config.get("judge") or {}

    try:
        cases = load_cases(ROOT / args.cases)
    except (ValueError, FileNotFoundError, yaml.YAMLError) as exc:
        print(f"用例文件有误：{exc}")
        return 1
    cases_by_id = {c["case_id"]: c for c in cases}
    if args.case_ids:
        wanted = {c.strip() for c in args.case_ids.split(",") if c.strip()}
        cases = [c for c in cases if c["case_id"] in wanted]
        missing = wanted - {c["case_id"] for c in cases}
        if missing:
            print(f"警告：以下 case_id 不存在：{sorted(missing)}")
    if args.category:
        cases = [c for c in cases if c.get("category") == args.category]
    if args.difficulty:
        cases = [c for c in cases if c.get("difficulty") == args.difficulty]
    if not cases:
        print("没有匹配的用例，退出。")
        return 1

    model_cfgs = config.get("models") or []
    if args.models:
        wanted = {m.strip() for m in args.models.split(",") if m.strip()}
        model_cfgs = [m for m in model_cfgs if m.get("name") in wanted]
        missing = wanted - {m.get("name") for m in model_cfgs}
        if missing:
            print(f"警告：config.yaml 中不存在模型：{sorted(missing)}")
    if not model_cfgs:
        print("没有可跑的模型，请检查 --models 与 config.yaml。")
        return 1

    repeat = args.repeat or int(run_cfg.get("repeat", 1) or 1)
    concurrency = args.concurrency or int(run_cfg.get("concurrency", 1) or 1)
    judge_sample = float(args.judge_sample) if args.judge_sample is not None else float(judge_cfg.get("sample", 1.0) or 1.0)

    clients = {}
    for model_cfg in model_cfgs:
        try:
            clients[model_cfg["name"]] = ModelClient(model_cfg, run_cfg, mock=args.mock)
        except RuntimeError as exc:
            print(f"跳过模型 {model_cfg['name']}：{exc}")

    judge_obj = None
    if not args.no_judge and judge_cfg.get("enabled", True):
        try:
            judge_obj = Judge(judge_cfg, mock=args.mock)
        except RuntimeError as exc:
            print(f"跳过 LLM judge：{exc}（结果将只有规则判定，可稍后用 judge.py 补打）")

    run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
    run_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    csv_path = ROOT / args.out if not Path(args.out).is_absolute() else Path(args.out)
    traj_dir = csv_path.parent / "trajectories" / run_id

    tasks = [(clients[m["name"]], m, case, rep) for m in model_cfgs if m["name"] in clients
             for case in cases for rep in range(1, repeat + 1)]
    if not tasks:
        print("没有可执行的任务（检查 API key 环境变量）。")
        return 1

    existing = [] if args.no_resume else load_existing(csv_path)
    done_keys = {(row.get("model"), row.get("case_id"), str(row.get("repeat"))) for row in existing}
    pending = [t for t in tasks if (t[1]["name"], t[2]["case_id"], str(t[3])) not in done_keys]
    if len(pending) < len(tasks):
        print(f"断点续跑：跳过已完成的 {len(tasks) - len(pending)} 条任务")
    if args.limit:
        pending = pending[: args.limit]
    if not pending:
        print("所有任务都已完成，直接重新汇总。")
        print_summary(existing, csv_path.parent)
        return 0

    print(f"开始评测：{len(pending)} 条任务 | 模型 {len(clients)} 个 | 用例 {len(cases)} 条 | "
          f"并发 {concurrency} | judge={'on' if judge_obj else 'off'}{' (mock)' if args.mock else ''}")

    rows_new = []
    progress_lock = threading.Lock()
    finished = 0

    def work(task):
        client, model_cfg, case, rep = task
        run_case_input = dict(case)
        run_case_input["_repeat"] = rep
        return run_case(run_case_input, model_cfg, client, run_cfg, judge_obj, judge_sample,
                        run_id, run_ts, traj_dir, args.mock)

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        futures = {pool.submit(work, task): task for task in pending}
        for future in as_completed(futures):
            task = futures[future]
            try:
                row = future.result()
            except Exception as exc:  # 极端情况兜底，保证其余用例继续
                client, model_cfg, case, rep = task
                row = {key: "" for key in RESULT_COLUMNS}
                row.update({
                    "run_id": run_id, "run_ts": run_ts, "model": model_cfg["name"],
                    "case_id": case["case_id"], "category": case.get("category", ""),
                    "difficulty": case.get("difficulty", ""), "repeat": rep,
                    "passed": "", "pass_reason": "脚本异常",
                    "error": f"{type(exc).__name__}: {exc}",
                })
            rows_new.append(row)
            with progress_lock:
                finished += 1
                flag = {"1": "PASS", "0": "FAIL"}.get(str(row.get("passed")), "N/A")
                print(f"[{finished:>3}/{len(pending)}] {row['model']:<16} {row['case_id']:<10} r{row['repeat']} "
                      f"{flag:<4} steps={row.get('steps') or 0} tools={row.get('tool_calls') or 0} "
                      f"{row.get('latency_s') or 0}s tok={row.get('total_tokens') or 0}")

    all_rows = existing + rows_new
    spotcheck_path = export_spotcheck(rows_new, cases_by_id, csv_path.parent / "spotcheck.csv", args.human_sample)
    write_results(csv_path, all_rows)

    print(f"\n结果已写入：{csv_path}")
    if spotcheck_path:
        print(f"人工抽检表：{spotcheck_path}（填写 human_passed 1/0 后可运行 "
              f"python summarize.py --calibrate {spotcheck_path}）")
    print_summary(all_rows, csv_path.parent)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
