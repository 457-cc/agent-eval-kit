# 快速上手（10 分钟版）

目标：不花钱、不配 key，先把整条链路跑通，看到 `results.csv` 和汇总表。

完整说明见仓库根目录的 [README](../README.md)。

---

## Step 1：装依赖（约 2 分钟）

```powershell
cd agent-eval-kit
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

看到 `(.venv)` 前缀说明激活成功。检查：

```powershell
python --version
python -m pip show openai | Select-String "^Version:"
```

---

## Step 2：离线跑 3 条（约 10 秒）

不需要 key，`--mock` 用假模型 + 启发式判定：

```powershell
python run_eval.py --mock --models glm-5.3-flash --limit 3 --out results/demo-mock/results.csv
```

正常输出长这样：

```
开始评测：3 条任务 | 模型 1 个 | 用例 16 条 | 并发 2 | judge=on (mock)
[  1/3] glm-5.3-flash    case-002   r1 PASS steps=2 tools=1 0s tok=608
...
结果已写入：...\results\demo-mock\results.csv
```

---

## Step 3：看结果

```powershell
Import-Csv results/demo-mock/results.csv |
  Select-Object model,case_id,repeat,passed,rule_score,judge_overall | Format-Table -AutoSize

python summarize.py --results results/demo-mock/results.csv --by-category
```

产物：

| 文件 | 内容 |
| --- | --- |
| `results/demo-mock/results.csv` | 一行 = 模型 × 用例 × repeat |
| `results/demo-mock/summary.csv` | 按模型汇总（pass_rate、平均步数、token、成本） |
| `results/demo-mock/summary_by_category.csv` | 模型 × 类别 |
| `results/demo-mock/trajectories/<run_id>/*.json` | 每条用例的完整轨迹 |

---

## Step 4：接真实模型（有 key 再做）

1. 在 [bigmodel.cn](https://bigmodel.cn) 控制台创建 API Key。
2. 根目录建 `.env`：

```powershell
Copy-Item .env.example .env
# 编辑 .env，写入：ZHIPU_API_KEY=你的key
```

3. 先冒烟 3 条，再全量：

```powershell
python run_eval.py --models glm-5.3-flash --limit 3 --concurrency 1
python run_eval.py --models glm-5.3-flash --concurrency 2
```

启动日志里要先看到 `已加载 .env：<路径>`；没有这行说明 key 没读到，见 [错误对照表](troubleshooting.md)。

---

## Step 5：常用变体

```powershell
# 只跑安全类用例
python run_eval.py --category safety

# 固定两条用例重复 3 次看稳定性
python run_eval.py --case-ids case-001,case-002 --repeat 3

# 只跑规则、不调 judge（省钱）
python run_eval.py --no-judge

# judge 只抽 30%，其余事后补打
python run_eval.py --judge-sample 0.3
python judge.py --results results/results.csv

# 断点续跑：同样命令再跑一次即可；要全部重跑就加 --no-resume
python run_eval.py --models glm-5.3-flash --no-resume
```

---

## 记住三个约定

1. `run_eval.py --out` 写的是**文件路径**；`summarize.py --out-dir` 写的是**目录**。
2. 断了就重跑同一条命令，靠 `(model, case_id, repeat)` 自动续跑；换 `--out` 路径等于换一份新结果。
3. 真实结论一定要跑真模型；`--mock` 只证明链路通。
