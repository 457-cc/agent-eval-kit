#!/usr/bin/env python3
"""结果汇总与人工抽检校准。

用法：
    python summarize.py                                   # 汇总默认结果文件
    python summarize.py --results results/results.csv
    python summarize.py --calibrate results/spotcheck.csv # 人工 vs judge 一致率
    python summarize.py --calibrate results/spotcheck.csv --detail   # 附带分歧明细
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent


def load_csv(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, encoding="utf-8-sig")
    for col in ("passed", "judge_overall", "steps", "tool_calls", "latency_s",
                "total_tokens", "prompt_tokens", "completion_tokens", "cost"):
        if col in df.columns:
            df[col + "_num"] = pd.to_numeric(df[col], errors="coerce")
    return df


def build_summary(df: pd.DataFrame) -> pd.DataFrame:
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
    if "failure_type" in df.columns:
        fails = df[~df["failure_type"].fillna("").astype(str).isin(["", "none"])]
        top = fails.groupby("model")["failure_type"].agg(
            lambda s: s.value_counts().index[0] if len(s) else ""
        )
        summary["top_failure"] = [top.get(model, "") for model in summary.index]
    return summary


def build_category_summary(df: pd.DataFrame) -> pd.DataFrame:
    return df.groupby(["model", "category"], sort=False).agg(
        runs=("case_id", "size"),
        pass_rate=("passed_num", lambda s: round(s.mean() * 100, 1)),
        avg_steps=("steps_num", lambda s: round(s.mean(), 2)),
        avg_latency_s=("latency_s_num", lambda s: round(s.mean(), 2)),
        avg_judge=("judge_overall_num", lambda s: round(s.mean(), 1) if s.notna().any() else None),
    )


def _to_binary(series: pd.Series) -> pd.Series:
    mapping = {
        "1": 1, "0": 0, "true": 1, "false": 0, "pass": 1, "fail": 0,
        "通过": 1, "不通过": 0, "是": 1, "否": 0, "y": 1, "n": 0,
    }
    cleaned = series.astype(str).str.strip().str.lower().map(mapping)
    return cleaned


def calibrate(path: Path, show_detail: bool = False) -> None:
    df = pd.read_csv(path, encoding="utf-8-sig")
    if "human_passed" not in df.columns:
        print("抽检表缺少 human_passed 列。")
        return

    human = _to_binary(df["human_passed"])
    judged = _to_binary(df["judge_passed"]) if "judge_passed" in df.columns else pd.Series(dtype=float)

    both = human.notna() & judged.notna()
    df = df[both].copy()
    df["human"] = human[both].astype(int)
    df["judge"] = judged[both].astype(int)
    if df.empty:
        print("还没有可校准的数据：请在 spotcheck.csv 的 human_passed 列填 1/0 后重试。")
        return

    agreement = (df["human"] == df["judge"]).mean()
    print(f"样本数：{len(df)}")
    print(f"人工与 judge 判定一致率：{agreement * 100:.1f}%")
    print("\n混淆矩阵（行=人工，列=judge）：")
    print(pd.crosstab(df["human"], df["judge"], rownames=["human"], colnames=["judge"]).to_string())

    if "human_failure_type" in df.columns:
        typed = df[df["human_failure_type"].fillna("").astype(str).str.strip() != ""]
        if not typed.empty and "failure_type" in typed.columns:
            same = (typed["human_failure_type"].astype(str).str.strip()
                    == typed["failure_type"].astype(str).str.strip()).mean()
            print(f"\n失败类型一致率（{len(typed)} 条已标注）：{same * 100:.1f}%")

    disagreement = df[df["human"] != df["judge"]]
    print(f"\n分歧条数：{len(disagreement)}")
    if show_detail and not disagreement.empty:
        cols = [c for c in ("model", "case_id", "human", "judge", "judge_overall",
                            "failure_type", "judge_reason", "human_note") if c in disagreement.columns]
        print(disagreement[cols].to_string(index=False, max_colwidth=40))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="评测结果汇总 / 人工抽检校准")
    parser.add_argument("--results", default="results/results.csv", help="结果 CSV")
    parser.add_argument("--out-dir", default="", help="汇总表输出目录，默认与结果文件同目录")
    parser.add_argument("--by-category", action="store_true", help="额外输出按类别汇总")
    parser.add_argument("--calibrate", default="", help="对人工抽检表做一致率校准")
    parser.add_argument("--detail", action="store_true", help="校准模式下打印分歧明细")
    args = parser.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    if args.calibrate:
        path = Path(args.calibrate)
        if not path.is_absolute():
            path = ROOT / path
        calibrate(path, args.detail)
        return 0

    results = Path(args.results)
    if not results.is_absolute():
        results = ROOT / results
    if not results.is_file():
        print(f"结果文件不存在：{results}")
        return 1

    df = load_csv(results)
    out_dir = Path(args.out_dir) if args.out_dir else results.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    summary = build_summary(df)
    summary_path = out_dir / "summary.csv"
    summary.to_csv(summary_path, encoding="utf-8-sig")
    print("===== 汇总（按模型）=====")
    print(summary.to_string())
    print(f"\n已写入：{summary_path}")

    if args.by_category:
        category = build_category_summary(df)
        category_path = out_dir / "summary_by_category.csv"
        category.to_csv(category_path, encoding="utf-8-sig")
        print("\n===== 汇总（模型 × 类别）=====")
        print(category.to_string())
        print(f"\n已写入：{category_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
