# Agent 能力评测小项目

一套可以直接填用例、跑起来就出结果的小型 agent 评测工具：YAML 用例 → 多模型批量跑测 → 规则判定 + LLM-as-judge → CSV 汇总（pandas / Excel 可用）。

## 目录结构

```
agent-eval-kit/
├─ cases/cases.yaml        # 用例集（带字段说明注释 + 10 条示例）
├─ config.yaml             # 模型列表、价格、judge、并发等配置
├─ data/                   # 给 agent 读的只读数据（工具限定在此目录）
├─ prompts/judge_prompt.md # judge 提示词（固定 JSON 输出）
├─ tools.py                # 内置工具：calculator / current_time / list_files / read_file
├─ run_eval.py             # 跑测主脚本
├─ judge.py                # judge 打分模块 + 补打命令行
├─ summarize.py            # 结果汇总 + 人工抽检校准
├─ requirements.txt
├─ .env.example            # API key 模板
└─ results/                # 运行产物
   ├─ results.csv          # 主结果表（一行 = 一个模型 × 一个用例）
   ├─ summary.csv          # 按模型汇总
   ├─ summary_by_category.csv
   ├─ spotcheck.csv        # 人工抽检表（填完可算一致率）
   └─ trajectories/        # 每条用例的完整轨迹 JSON，便于复现
```

## 1. 安装

```powershell
cd agent-eval-kit
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## 2. 配置 Key

复制 `.env.example` 为 `.env`，填入要跑的厂商 key（只填要跑的即可，缺 key 的模型会自动跳过）：

```
# 零成本跑测只需要这一行
ZHIPU_API_KEY=你的智谱key

# 需要对比付费模型时再填
DEEPSEEK_API_KEY=sk-xxx
DASHSCOPE_API_KEY=sk-xxx
MOONSHOT_API_KEY=sk-xxx
```

智谱 key 在智谱开放平台控制台（[bigmodel.cn](https://bigmodel.cn)）的「API Keys」页面创建。注意 API 网关地址（`config.yaml` 里的 `base_url`）与网页控制台地址不是同一个，若接口报地址无效/404，以控制台「API 文档」里给出的网关地址为准。

`.env` 的查找顺序是：脚本目录（`agent-eval-kit/`）→ `--config` 所在目录 → 当前工作目录，所以从父目录执行 `python agent-eval-kit/run_eval.py` 也能读到；UTF-8 BOM 也能正常识别。启动时会打印实际加载的 `.env` 路径，没读到 key 时会列出已尝试的位置。

## 3. 先离线跑通（不花钱）

```powershell
python run_eval.py --mock
```

`--mock` 用假模型 + 启发式打分，验证 YAML、工具调用、CSV、汇总整条链路。看到 `results/results.csv` 和汇总表即说明环境没问题。

## 4. 真实跑测

### 4.1 零成本：只跑智谱 GLM-5.3-Flash

`config.yaml` 里模型和 judge 都已默认指向智谱 GLM-5.3-Flash（新版平台注册后赠送额度对应的模型），填好 `ZHIPU_API_KEY` 后直接跑：

```powershell
# 全量跑 10 条用例（被测模型 + judge 都是 glm-5.3-flash，赠送额度内 0 成本）
python run_eval.py --models glm-5.3-flash --concurrency 2

# 先冒烟 3 条，确认能通再全量
python run_eval.py --models glm-5.3-flash --limit 3 --concurrency 1
```

说明：

- `cost` 列按 0 估算，`config.yaml` 里智谱条目价格填的是 0（赠送额度内免费）。
- 模型名用接口 ID（`glm-5.3-flash`）；控制台显示的是 `GLM-5.3-Flash`，直接粘过去也能用，脚本会自动转小写。若接口提示模型不存在，按控制台 API 文档里的 ID 改 `config.yaml` 的 `model:` 一行即可，不用改代码。
- 赠送额度有并发与频率限制，`--concurrency` 建议 1-2；遇到 429 就降到 1 并调大 `run.timeout`。
- judge 也用 glm-5.3-flash 属于「同模型自评」，可能有偏好；要更客观就改 `config.yaml` 的 `judge` 三行（`model` / `base_url` / `api_key_env`）换成 GLM-5.4 或别家模型，再用 `python judge.py --all` 重打。
- 想对比旗舰 GLM-5.4：取消 `config.yaml` 里 `glm-5.4` 条目的注释（并按官网填价格），把 `--models` 写成 `glm-5.3-flash,glm-5.4`。

### 4.2 多模型对比

```powershell
# 全量：config.yaml 里的所有模型 × 所有用例
python run_eval.py

# 只跑两个模型
python run_eval.py --models deepseek-chat,qwen-plus

# 冒烟：先跑 6 条看看
python run_eval.py --models deepseek-chat --limit 6 --concurrency 1

# 固定用例、每条重复 3 次看稳定性
python run_eval.py --case-ids case-001,case-002 --repeat 3
```

常用参数：`--concurrency` 并发数、`--judge-sample 0.3` 只抽 30% 走 LLM judge、`--no-judge` 关闭 judge、`--no-resume` 忽略历史重跑。中断后直接重跑同一条命令即可续跑，已完成的（模型, case_id, repeat）会自动跳过。

## 5. 结果字段

| 列 | 含义 |
| --- | --- |
| `passed` | 最终是否通过：`1`/`0`/空（无法判定） |
| `pass_reason` | 通过/失败原因 |
| `rule_passed` / `rule_score` / `rule_detail` | 规则判定结果与逐条命中明细 |
| `judge_mode` | `llm` 真 judge / `heuristic` 兜底 / `skipped` 未抽中 |
| `judge_overall` 等 | 综合分与三个维度分（correctness / completeness / process） |
| `failure_type` | 失败类型枚举（factual_error、incomplete、format_error…） |
| `steps` / `tool_calls` | 模型轮次 / 工具调用次数（平均步数就取 `steps`） |
| `latency_s` / `total_tokens` / `cost` | 耗时、token 数、按 config 价格估算的成本 |
| `human_*` | 人工抽检列，默认空 |

判定逻辑：用例 `criteria.mode` 为 `rule` 只看规则，`judge` 只看 LLM 分数，`both`（默认）要求规则全通过且 judge 综合分 ≥ `pass_threshold`。judge 调用失败会降级为 `heuristic`，不阻塞评测。

## 6. 汇总

```powershell
python summarize.py                          # 通过率、平均步数、耗时、token、成本
python summarize.py --by-category             # 再加模型 × 类别
```

也可以直接用 pandas / Excel 打开 `results/results.csv` 自己透视，示例：

```python
import pandas as pd
df = pd.read_csv("results/results.csv", encoding="utf-8-sig")
df.groupby("model")[["passed", "steps", "latency_s", "total_tokens", "cost"]].mean()
```

## 7. LLM-as-judge 与人工校准

judge 返回固定结构：

```json
{
  "scores": {"correctness": 85, "completeness": 80, "process": 90},
  "overall": 85,
  "passed": true,
  "failure_type": "none",
  "reason": "结论正确，步骤清晰，工具参数无误",
  "missing_points": [],
  "suggestion": "可补充边界说明"
}
```

抽样时（`--judge-sample < 1`）或 judge 报错时，结果里会留空 / 标 `heuristic`，之后补打：

```powershell
python judge.py --results results/results.csv          # 只打没走 LLM 的行
python judge.py --results results/results.csv --all    # 全部重打（换 judge 模型/提示词后）
```

人工抽检校准：

```powershell
python run_eval.py --human-sample 0.2     # 生成 results/spotcheck.csv
# 在 spotcheck.csv 里填 human_passed(1/0)、human_failure_type、human_note
python summarize.py --calibrate results/spotcheck.csv --detail
```

会输出人工与 judge 的一致率、混淆矩阵、失败类型一致率和分歧明细，用来判断 judge 是否可信、提示词要不要调。

## 8. 扩展

- **加用例**：在 `cases/cases.yaml` 追加，字段写法见文件头注释；`case_id` 不能重复。
- **加模型**：在 `config.yaml` 的 `models` 里加一项（`base_url` 兼容 OpenAI 格式即可），价格填官网当期单价。
- **加工具**：在 `tools.py` 写实现 → 加 `TOOL_SCHEMAS` → 在 `dispatch` 分支，示例用例即可考察新工具。
- **调 judge**：改 `prompts/judge_prompt.md`（占位符 `{{input}}`、`{{expected}}`、`{{criteria}}`、`{{trajectory}}`、`{{final_answer}}` 等），再用 `judge.py --all` 重打。

## 注意事项

- 价格字段是示例值，只影响 `cost` 列，请按官网更新；智谱条目填的是 0（赠送额度内免费，超额计费以控制台为准）。
- 并发默认 2，遇到限流（429）调小 `--concurrency` 或改用串行；赠送额度的具体限流以控制台当期规则为准。
- 工具沙箱限定在 `data/` 目录，不会读写项目外文件。
- judge 建议用与被测模型不同的模型，减少自评偏好；默认的 glm-5.3-flash 同时做被测与裁判属于零成本折中方案。
