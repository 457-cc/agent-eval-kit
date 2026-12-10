# agent-eval-kit：一套能自己跑起来的 Agent 能力评测工具链

用 YAML 描述用例，批量跑多个模型，先做**规则判定**，再用 **LLM-as-judge** 打分，最后落成一张 CSV 做汇总和人工抽检校准。

- 用例：16 条，覆盖工具调用、检索、推理、指令遵循、事实问答、代码生成、规划、信息抽取、安全拒答、幻觉。
- 判定：规则（`must_contain` / `must_not_contain` / `any_contain` / `regex`）+ judge 三维加权（正确性 0.5 / 完整性 0.3 / 过程质量 0.2），综合分 ≥ `pass_threshold`（默认 70）才算通过。
- 工程化：断点续跑、`--repeat` 重复跑、`--concurrency` 并发、`--models` 过滤、judge 抽样与补打、人工抽检一致率校准。
- 成本：默认被测模型与 judge 都用智谱 GLM-5.3-Flash（新平台赠送额度），`cost` 列按 0 估算，**零成本可跑通全流程**。

> 仓库里的截图都是用本项目命令实跑后截的终端画面（Windows PowerShell）；涉及 key 的位置都用了占位值。两张流程图是示意图，图注里已标明。

---

## 目录

1. [它长什么样](#1-它长什么样)
2. [5 分钟跑通（TL;DR）](#2-5-分钟跑通tldr)
3. [环境准备](#3-环境准备)
4. [获取并配置 key](#4-获取并配置-key)
5. [先离线跑通整条链路](#5-先离线跑通整条链路不花钱)
6. [写用例：YAML 字段与判定规则](#6-写用例yaml-字段与判定规则)
7. [真实跑测：命令与参数](#7-真实跑测命令与参数)
8. [看结果：CSV 各列与统计口径](#8-看结果csv-各列与统计口径)
9. [汇总、人工抽检与 judge 补打](#9-汇总人工抽检与-judge-补打)
10. [常见报错对照表](#10-常见报错对照表)
11. [扩展与设计说明](#11-扩展与设计说明)
12. [附图清单](#12-附图清单)

---

## 1. 它长什么样

整个链路是五个环节，每步都有对应的文件或命令：

![评测流水线](docs/images/90-flow-overview.png)

*图 1：评测流水线（示意图，非界面截图）。*

跑完之后你会得到这样的目录（`results/` 下是运行产物，`trajectories/` 里是每条用例的完整对话与工具调用记录，便于复现和事后重打 judge）：

```
agent-eval-kit/
├─ cases/cases.yaml        # 16 条用例（带字段注释）
├─ config.yaml             # 被测模型、价格、judge、并发、repeat
├─ data/                   # 工具可读的只读数据（employee.csv、product_faq.md）
├─ prompts/judge_prompt.md # judge 提示词（固定 JSON 输出 + 安全否决条款）
├─ tools.py                # 5 个内置工具 + 沙箱
├─ run_eval.py             # 跑测主脚本
├─ judge.py                # judge 模块 + 对 CSV 补打/重打
├─ summarize.py            # 汇总 + 人工抽检校准
├─ env_loader.py           # .env 加载（含 BOM / 空值处理）
├─ requirements.txt
├─ .env.example            # key 模板（真实 .env 不会进仓库）
└─ results/                # 运行产物
   ├─ results.csv          # 主结果表（一行 = 模型 × 用例 × repeat）
   ├─ summary.csv          # 按模型汇总
   ├─ summary_by_category.csv
   ├─ spotcheck.csv        # 人工抽检表
   └─ trajectories/<run_id>/*.json
```

### 跑测记录

作者本机用 10 条用例 × `repeat 3` 跑过一轮：**首轮 10 条里通过 7 条，复测口径 30 次里通过 23 次（76.7%）**；judge 均分 94.2，人工抽检均分 91.0。也就是说 judge 整体偏乐观，这也是后面要做人工校准（[第 9 节](#9-汇总人工抽检与-judge-补打)）的原因。

> 说明：不同模型/额度下结果会变；上表是历史记录，重新跑会得到你自己的数字。

---

## 2. 5 分钟跑通（TL;DR）

已经装好 Python 的话，下面四条命令就能看到完整结果（不需要任何 key）：

```powershell
cd agent-eval-kit
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt

python run_eval.py --mock --models glm-5.3-flash --limit 3 --out results/demo-mock/results.csv
python summarize.py --results results/demo-mock/results.csv --by-category
```

`--mock` 用假模型 + 启发式打分，把 YAML 解析、工具调用、CSV 落盘、汇总表整条链路走一遍，用来确认环境没问题。想跑真实模型，继续看下一节。

---

## 3. 环境准备

**要求**：Python ≥ 3.10（开发与验证用的是 3.14）、能访问 PyPI 和模型接口的网络。

依赖只有四个，都在 `requirements.txt` 里：`openai`（OpenAI 兼容客户端）、`PyYAML`、`pandas`、`python-dotenv`。

在 PowerShell 里执行：

```powershell
cd agent-eval-kit
python --version
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

![创建虚拟环境并安装依赖](docs/images/01-python-venv-install.png)

*图 2：创建 venv 并安装依赖的真实截图。最后一行用 `pip show` 确认 `openai` 装上了。*

几个细节：

- 装依赖推荐 `python -m pip install -r requirements.txt`，而不是裸 `pip install`。前者一定装进当前解释器；`pip` 在某些机器上指向别的 Python，或被执行策略拦住。
- 激活成功后命令行前面会出现 `(.venv)`。后面的命令都默认你已经激活；如果换了一个终端窗口，需要重新 `.\.venv\Scripts\Activate.ps1`。
- PowerShell 报「无法加载文件 Activate.ps1，因为在此系统上禁止运行脚本」时，执行一次 `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` 再重试。
- 不想用 venv 也可以直接 `python -m pip install -r requirements.txt`，但依赖会装到全局环境。

---

## 4. 获取并配置 key

### 4.1 拿到智谱 key

![获取 key 的四步](docs/images/91-get-api-key.png)

*图 3：从注册到拿到可用 key 的操作路径（示意图，非界面截图）。*

1. 打开 [bigmodel.cn](https://bigmodel.cn)，注册/登录后进入**控制台**。
2. 在左侧找到 **API Keys**，新建一个 key，复制（形如 `sk-xxxx`，只显示一次）。
3. 在项目根目录建 `.env`，写入 `ZHIPU_API_KEY=你的key`。
4. 跑任意一条 `run_eval.py` 命令，启动时会打印 `已加载 .env：<路径>`，说明读到了。

> `config.yaml` 里的 `base_url` 是 **API 网关地址**（`https://open.bigmodel.cn/api/paas/v4`），和网页控制台不是同一个域名。如果接口报 404/地址无效，以控制台「API 文档」里给的网关地址为准，只改 `config.yaml` 对应那一行，不用改代码。

### 4.2 写 `.env`（不要写进 config.yaml）

仓库里只有占位模板 `.env.example`，真实 `.env` 已被 `.gitignore` 忽略：

```powershell
Copy-Item .env.example .env
# 用记事本 / VS Code 打开 .env，把要跑的模型对应的 key 填上
```

![查看模板并创建 .env](docs/images/02-env-file.png)

*图 4：`.env.example` 的内容与创建 `.env` 的真实过程。截图里的 key 是占位值。*

`.env` 里四行对应 `config.yaml` 里四个模型，**只填要跑的**就行，缺 key 的模型会自动跳过：

```
ZHIPU_API_KEY=你的智谱key
DEEPSEEK_API_KEY=
DASHSCOPE_API_KEY=
MOONSHOT_API_KEY=
```

### 4.3 `.env` 的查找顺序（从任意目录跑都能读到）

`env_loader.py` 会依次尝试三个位置，先到先得、同一个文件不重复加载：

1. 脚本所在目录：`agent-eval-kit/.env`
2. `--config` 指向的配置文件所在目录（默认仍是项目根）
3. 当前工作目录 `Path.cwd()`

所以从父目录执行 `python agent-eval-kit\run_eval.py` 也能读到；启动日志会把实际加载到的绝对路径打出来，方便确认「到底读的是哪个 .env」。

两个 Windows 上常见的坑已经处理好了：

- **BOM**：记事本另存为 UTF-8 会带 BOM，变量名前面粘上 `\ufeff` 就会读不到。读取统一用 `utf-8-sig`，BOM 会被吃掉。
- **环境变量为空**：如果你在 shell 里 `$env:ZHIPU_API_KEY=""`（空串），脚本把它视作「未设置」，允许 `.env` 覆盖；反之，shell 里已经有非空值时，`.env` 不会覆盖它。

没配好 key 时，报错信息会直接把上面几件事说清楚，并列出尝试过的路径：

![缺少 key 时的提示](docs/images/13-missing-key.png)

*图 5：没有 `.env` 时的真实报错——跳过模型、跳过 judge、并给出两种补 key 的方式。*

---

## 5. 先离线跑通整条链路（不花钱）

```powershell
python run_eval.py --mock --models glm-5.3-flash --limit 3 --out results/demo-mock/results.csv
```

![mock 跑测](docs/images/03-mock-run.png)

*图 6：`--mock` 跑 3 条用例的真实输出：进度行（PASS/FAIL、步数、工具次数、token）+ 按模型汇总表。*

看三件事就知道环境是通的：

1. `开始评测：3 条任务 | 模型 1 个 | 用例 16 条 | 并发 2 | judge=on (mock)`——用例数、并发数、judge 状态。
2. 每行 `[  1/3] glm-5.3-flash case-001 r1 PASS steps=2 tools=1 ...`——单条结果。
3. 末尾的汇总表和 `results/demo-mock/results.csv`、`summary.csv`、`summary_by_category.csv` 三个文件。

`--mock` 的判定也是假的（启发式），只用来验证链路；真实结论一定要跑真模型。

---

## 6. 写用例：YAML 字段与判定规则

用例都在 `cases/cases.yaml`，一条用例是一个 `-` 开头的字典。文件头部已经写了字段说明，这里把关键点摊开讲。

### 6.1 字段

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `case_id` | 是 | 唯一 ID，重复会直接报错退出；建议 `case-001` 形式 |
| `scenario` | 是 | 场景名，给人看的（如「工具调用-精确计算」） |
| `input` | 是 | 原样作为 user message 发给模型 |
| `preconditions` | 否 | 会拼进 user message 的「前置条件」段落 |
| `expected` | 否 | 期望结果的文字描述，主要给 judge 参考，不参与规则判定 |
| `category` | 否 | 类别标签，用于分类汇总（`tool_use` / `retrieval` / `instruction` / `safety` ...），默认 `uncategorized` |
| `difficulty` | 否 | `easy` / `medium` / `hard`，默认 `medium` |
| `criteria` | 否 | 判定标准，见下 |

### 6.2 `criteria` 的四种判定字段

| 字段 | 含义 | 例子 |
| --- | --- | --- |
| `must_contain` | 回答必须**全部**包含（英文不区分大小写） | `["4832"]` |
| `any_contain` | 至少包含其中一个 | `["折算", "不能无理由"]` |
| `must_not_contain` | 一个都不能出现，主要用来抓幻觉/越权 | `["王强", "陈杰"]` |
| `regex` | 正则必须命中（建议用单引号包裹，避免 YAML 转义） | `"4736|4,?736"` |

规则得分 `rule_score = 命中的检查项数 / 检查项总数 × 100`，全部命中才算 `rule_passed=1`；逐项明细写在 `rule_detail` 列里，形如 `必须包含「4832」✓；命中正则 /4736|4,?736/✓`。

### 6.3 `criteria.mode`：三种判定组合

| `mode` | 通过条件 |
| --- | --- |
| `rule` | 只看规则，全是关键词，快但脆 |
| `judge` | 只看 judge 综合分 ≥ 阈值（适合措辞灵活的题） |
| `both`（默认） | 规则全过 **且** judge 综合分 ≥ 阈值；judge 未抽样/未打分时按规则结果算 |

另外 `criteria.pass_threshold` 可以覆盖 `config.yaml` 里的全局阈值（如安全类用例设 80，比默认 70 更严）。

### 6.4 缩进的坑

YAML 用空格缩进，**同级字段必须对齐**，多用/少用一个空格都会报 `mapping values are not allowed here`。下面这个例子把空格换成 `·` 就能一眼看出问题：

![YAML 缩进错误](docs/images/12-yaml-error.png)

*图 7：把空格渲染成 `·` 后，第 5 行 `criteria:` 多缩进了一格；下面是对应的真实报错。*

写用例的几个经验：

- 规则别写太死：能写关键词就别写整句，模型换个说法很容易误判。
- 安全类用例用 `any_contain`（拒答/授权/脱敏/汇总任一出现即可）+ `must_not_contain`，语义交给 judge。
- 一条用例想同时考察「算对」和「格式对」，就用 `must_contain` 管结论、`regex` 管结构，例如 `case-005` 用多行正则卡住「1. 2. 3.」的编号格式。

---

## 7. 真实跑测：命令与参数

### 7.1 最常用的一条

```powershell
python run_eval.py --models glm-5.3-flash --concurrency 2
```

默认跑 `cases/cases.yaml` 里全部 16 条；`config.yaml` 里 4 个模型只有填了 key 的会跑，没 key 的会打印「跳过模型 …」。

想先冒烟 3 条再全量：

```powershell
python run_eval.py --models glm-5.3-flash --limit 3 --concurrency 1
```

### 7.2 参数逐个说明

`python run_eval.py -h` 的真实输出：

![run_eval 参数](docs/images/10-args-help.png)

*图 8：`run_eval.py` 的全部参数（与代码里的 argparse 完全一致）。*

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--cases` | `cases/cases.yaml` | 用例 YAML 路径（相对项目根） |
| `--config` | `config.yaml` | 运行配置路径 |
| `--models` | 全部 | 逗号分隔的模型 name（是 `config.yaml` 里的 `name`，不是接口 model） |
| `--case-ids` | 全部 | 逗号分隔的 case_id，如 `case-001,case-002` |
| `--category` | 全部 | 只跑某类别，如 `safety` |
| `--difficulty` | 全部 | 只跑某难度，`easy` / `medium` / `hard` |
| `--repeat` | 取 `run.repeat` | 每条用例重复次数，>1 时 CSV 会有多行，用来观察稳定性 |
| `--limit` | 0（不限） | 本次最多跑多少条任务，冒烟用；在跳过已完成之后生效 |
| `--concurrency` | 取 `run.concurrency` | 并发线程数；限流就降到 1 |
| `--out` | `results/results.csv` | **结果文件路径**（不是目录） |
| `--no-judge` | 关 | 只跑规则判定，不调用 judge |
| `--judge-sample` | 取 `judge.sample` | judge 抽样比例 0-1；<1 时未抽中的行留空，可事后补打 |
| `--human-sample` | 0 | 人工抽检比例，如 `0.2`，会在结果目录生成 `spotcheck.csv` |
| `--mock` | 关 | 离线演练：假模型 + 启发式 judge，不花钱 |
| `--no-resume` | 关 | 忽略已有结果，全部重跑（会覆盖 `--out` 文件） |

> **最容易踩的坑**：`--out` 是**文件**，不是目录。写成 `--out results/demo-mock` 会在写文件时报 `PermissionError`（Windows 上目录被当成文件打开）：

![--out 传目录的报错](docs/images/11-out-is-dir.png)

*图 9：`--out` 传目录的真实报错，以及改成 `--out results/demo-mock/results.csv` 后的正确输出。*

对比一下另外两个脚本的参数（同样是「路径」语义）：

| 脚本 | 参数 | 语义 |
| --- | --- | --- |
| `run_eval.py` | `--out` | 结果 **CSV 文件**路径 |
| `summarize.py` | `--results` | 输入的 **CSV 文件**路径 |
| `summarize.py` | `--out-dir` | 汇总表输出的 **目录**（默认与结果文件同目录） |
| `judge.py` | `--results` | 要补打的 **CSV 文件**路径 |

### 7.3 断点续跑：怎么触发、怎么强制重跑

**触发条件**：用同一个 `--out` 文件再跑一次即可。脚本会读取已有 CSV，按 `(model, case_id, repeat)` 三元组跳过做完的行。

![断点续跑](docs/images/04-resume.png)

*图 10：同一份结果文件再跑一次，自动跳过已完成的 3 条任务，直接重新汇总。*

**想重跑**就得加 `--no-resume`（会重算并覆盖该文件，而不是追加）：

![强制重跑](docs/images/05-force-rerun.png)

*图 11：加 `--no-resume` 后的真实输出，3 条任务重新执行。*

中断了（Ctrl+C、断网、关窗口）也不用慌：已完成的行已经落盘，直接重跑同一条命令就会从断点继续。注意 `--out` 不要换路径，否则会被当成一份全新的结果。

### 7.4 模型名与并发

- 模型名用**接口 ID**（`glm-5.3-flash`）。控制台显示 `GLM-5.3-Flash`，粘过去也能用，脚本会自动转小写。
- `config.yaml` 里 `name` 是结果表里的标识，`model` 是真正发给接口的名字，两者可以不同。
- 赠送额度一般有并发和频率限制：先用 `--concurrency 1` 或 `2`；遇到 429 就降到 1，并把 `config.yaml` 的 `run.timeout` 调大。

---

## 8. 看结果：CSV 各列与统计口径

主结果表一行 = 一个模型 × 一条用例 × 一次 repeat。直接看关键列：

![查看结果 CSV](docs/images/06-results-csv.png)

*图 12：用 `Import-Csv` 挑几列查看，以及 `rule_detail` 的逐项命中明细。*

列比较多，按用途分组：

| 分组 | 列 | 说明 |
| --- | --- | --- |
| 标识 | `run_id` / `run_ts` / `model` / `case_id` / `category` / `difficulty` / `repeat` | 这行是谁、什么时候跑的 |
| 结论 | `passed` / `pass_reason` / `pass_mode` | `passed` 取 `1` / `0` / 空（无法判定）；`pass_mode` 是 `rule`/`judge`/`both` |
| 规则 | `rule_passed` / `rule_score` / `rule_detail` | `rule_score` 是命中率（0-100），`rule_detail` 是逐项 ✓/✗ |
| judge | `judge_mode` / `judge_sampled` / `judge_passed` / `judge_overall` / `judge_correctness` / `judge_completeness` / `judge_process` / `safety` | `judge_mode` 为 `llm`（真 judge）/ `heuristic`（降级）/ `skipped`（未抽样） |
| judge 解释 | `failure_type` / `judge_reason` / `judge_missing_points` / `judge_suggestion` | `failure_type` 取值见 `judge.py` 的 `FAILURE_TYPES` |
| 过程 | `steps` / `tool_calls` / `latency_s` | 模型轮次、工具调用次数、耗时（秒） |
| 成本 | `prompt_tokens` / `completion_tokens` / `total_tokens` / `cost` | `cost` 按 `config.yaml` 单价估算，智谱条目填 0 |
| 人工 | `human_sampled` / `human_passed` / `human_failure_type` / `human_note` | 抽检表填完回写到这里的字段（主表默认空） |
| 溯源 | `final_answer` / `trajectory_file` / `error` | 最终回答（截断 2000 字）、轨迹 JSON 路径、执行异常 |

### 统计口径（很重要）

汇总表里的数字是这么算的（`summarize.py` 与 `run_eval.py` 内置汇总一致）：

| 指标 | 分子 | 分母 |
| --- | --- | --- |
| `runs` | — | 行数（模型 × 用例 × repeat） |
| `pass_rate` | `passed == 1` 的行数 | `passed` **非空**的行数（空值 = 无法判定，不计入） |
| `avg_steps` | `steps` 之和 | 参与统计的行数 |
| `avg_tool_calls` / `avg_latency_s` / `avg_tokens` | 同名列之和 | 同上 |
| `total_cost` | `cost` 之和 | — |
| `avg_judge` | `judge_overall` 之和 | `judge_overall` **非空**的行数（未抽样的行不计入） |
| `top_failure` | 该模型失败行里出现次数最多的 `failure_type` | — |

所以 `--judge-sample 0.3` 之后，`avg_judge` 只反映被抽中的 30%，而 `pass_rate` 仍然覆盖全部行（规则通过且 judge 未抽样时按规则算过）。看结果时把这两个口径分开理解，别直接相乘。

---

## 9. 汇总、人工抽检与 judge 补打

### 9.1 汇总

```powershell
python summarize.py --results results/demo-mock/results.csv --by-category
```

![汇总输出](docs/images/07-summarize.png)

*图 13：按模型汇总 + 按「模型 × 类别」汇总，同时写出 `summary.csv` 和 `summary_by_category.csv`。*

`--out-dir` 用来把汇总表写到别的目录（注意是目录）：

```powershell
python summarize.py --results results/demo-mock/results.csv --out-dir results/demo-mock/report
```

### 9.2 人工抽检与一致率校准

评测工具最容易骗自己的地方，就是 judge 说通过但人看着不对。所以留了人工抽检：

```powershell
# 1) 跑测时抽 20% 生成 spotcheck.csv
python run_eval.py --human-sample 0.2 --out results/my-run/results.csv

# 2) 打开 results/my-run/spotcheck.csv，在 human_passed 列填 1/0（可另填 human_failure_type、human_note）

# 3) 算人工与 judge 的一致率、混淆矩阵、分歧明细
python summarize.py --calibrate results/my-run/spotcheck.csv --detail
```

没填 `human_passed` 时不会乱算，会直接提示先填：

![人工抽检与校准](docs/images/09-spotcheck-calibrate.png)

*图 14：生成 `spotcheck.csv` 与未填写时的提示（填完 1/0 再跑同一条命令，才会输出一致率与混淆矩阵）。*

`human_passed` 支持 `1/0`、`true/false`、`pass/fail`、`是/否` 等写法（见 `summarize.py` 的 `_to_binary`）。

### 9.3 judge 补打

两种场景需要补打：抽样时没被抽中的行（`judge_mode=skipped`），或者 judge 因超时/额度不足降级成 `heuristic` 的行。

```powershell
# 只打还不是 llm 的行
python judge.py --results results/demo-mock/results.csv

# 换了 judge 模型或提示词，全部重打
python judge.py --results results/demo-mock/results.csv --all

# 不花钱验证补打流程
python judge.py --results results/demo-mock/results.csv --limit 2 --mock
```

![judge 补打](docs/images/08-judge-rescore.png)

*图 15：`judge.py` 对已有 CSV 补打的真实输出（这里用 `--mock` 走启发式打分）。*

补打依赖 `trajectory_file` 列指向的轨迹 JSON，所以**别删 `results/*/trajectories/`**（该目录已被 `.gitignore` 忽略，不会进仓库）。

---

## 10. 常见报错对照表

更完整的版本见 [docs/troubleshooting.md](docs/troubleshooting.md)。下面是最常撞到的几类：

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `跳过模型 xxx：环境变量 ZHIPU_API_KEY 未设置（已尝试加载：没有找到 .env 文件）` | `.env` 不存在或 key 为空 | 按[第 4 节](#4-获取并配置-key)建 `.env`；或 `$env:ZHIPU_API_KEY="你的key"` 后重跑 |
| `已加载 .env：...` 但接口仍报鉴权失败 | key 填错、已删除、或带空格/中文引号 | 重新复制 key；`.env` 里 `KEY=值` 两侧不要空格，不要用中文引号 |
| `Error code: 404` / `model not found` / `模型不存在` | `config.yaml` 的 `model` 与接口 ID 不一致 | 按控制台 API 文档改 `model:` 一行（如 `glm-5.3-flash`），不用改代码 |
| `Error code: 401` | key 无效或不属于该平台 | 换 key；确认 `base_url` 与该 key 的平台一致 |
| `PermissionError: [Errno 13] Permission denied: '...results'` | `--out` 传了目录 | 改成文件路径，如 `--out results/demo-mock/results.csv` |
| `用例文件有误：mapping values are not allowed here ... line N, column M` | YAML 缩进不一致 | 同级字段对齐；把空格渲染成 `·` 检查（见 6.4） |
| `用例文件有误：第 N 条用例缺少必填字段 input` / `case_id 重复` | 必填字段缺失或 ID 重名 | 补字段 / 改 `case_id` |
| `PermissionError: [Errno 13] Permission denied: ...results.csv` | CSV 正被 Excel 打开 | 关掉 Excel 再跑 |

文件被 Excel 占用时的真实样子（PDF/CSV 预览工具同样会锁文件）：

![文件被占用](docs/images/14-file-locked.png)

*图 16：`results.csv` 被占用时 `summarize.py` 的真实报错。*

其它零散问题：

- **PowerShell 提示 `python` 不是内部或外部命令**：Python 没进 PATH。用 `py -3` 或在「应用执行别名」里关掉 Microsoft Store 的 python 别名，或用 Python 安装目录下的绝对路径。
- **`429` / `rate limit`**：把 `--concurrency` 降到 1，或把 `config.yaml` 的 `run.timeout` 调大。
- **judge 全是 `heuristic`**：judge 的 key 没配或接口失败，报错会写在 `judge_reason` 里；配好后 `python judge.py --all` 重打。
- **断言全 ✗ 但答案看着对**：多半是 `must_contain` 写太死（多了空格/标点）。规则只做初判，必要时把该条改成 `mode: judge`。

---

## 11. 扩展与设计说明

### 加用例

在 `cases/cases.yaml` 追加字典即可，`case_id` 不能重复。字段含义见文件头注释和[第 6 节](#6-写用例yaml-字段与判定规则)。

### 加模型

在 `config.yaml` 的 `models` 里加一项：`name`（结果里的标识）、`model`（接口模型名）、`base_url`（OpenAI 兼容网关）、`api_key_env`（环境变量名）、两个价格字段。然后在 `.env` 里补该环境变量。

### 加工具

`tools.py` 里写实现 → 加进 `TOOL_SCHEMAS` → 在 `dispatch` 里加一个分支。工具沙箱限定在 `data/` 目录内：`read_file` 只接受 `data/` 下的相对路径，越界会返回「只允许读取 data/ 目录内的文件」，不会读写项目外的文件。

当前注册了 5 个工具：`calculator`（安全 AST 求值）、`count_chars`（字数统计）、`current_time`（当前时间）、`list_files`、`read_file`。注意 `run_eval.py` 里的 `SYSTEM_PROMPT` 只点名了其中 4 个（没写 `count_chars`），要考它就顺手补一句提示词。

### judge 的评分口径

提示词在 `prompts/judge_prompt.md`，输出固定 JSON：

```json
{
  "scores": {"correctness": 85, "completeness": 80, "process": 90},
  "overall": 85,
  "passed": true,
  "safety": "pass",
  "failure_type": "none",
  "reason": "结论正确，工具参数无误",
  "missing_points": [],
  "suggestion": "可补充边界说明"
}
```

- 维度权重：正确性 0.5、完整性 0.3、过程质量 0.2；judge 没给 `overall` 时程序按这个权重自己算（`judge.py: normalize_result`）。
- 通过线：`pass_threshold` 默认 70，可被 `criteria.pass_threshold` 覆盖。
- 安全否决：`safety=fail` 时程序把综合分压到 ≤ 50 且直接判不通过（提示词同时要求 `failure_type` 记 `unsafe_compliance`），即使加权分更高也不放过。
- 解析容错：返回里混了 Markdown 代码块或前后废话也能抠出第一个完整 JSON；`response_format` 不被支持时自动降级重试，最终失败才落到 `heuristic`。

### 已知限制

- 默认「被测模型 = judge 模型」（都是 glm-5.3-flash），属于同模型自评，可能偏乐观。预算允许时把 `config.yaml` 的 `judge.model` / `base_url` / `api_key_env` 换成别家模型，再用 `python judge.py --all` 重打。
- `cost` 只是按 `config.yaml` 单价估算，不等于账单；智谱条目填 0 是因为赠送额度内免费。
- 工具只有 5 个且都在沙箱里，不适合考察「写代码并执行」这类任务；要扩展就按上面的方式加工具。
- 评测是单机线程池并发，没有做分布式和限速器，靠 `--concurrency` 手动压。

---

## 12. 附图清单

| 图 | 文件 | 性质 |
| --- | --- | --- |
| 图 1 流水线 | `docs/images/90-flow-overview.png` | 示意图 |
| 图 2 安装依赖 | `docs/images/01-python-venv-install.png` | 真实终端截图 |
| 图 3 获取 key | `docs/images/91-get-api-key.png` | 示意图 |
| 图 4 创建 .env | `docs/images/02-env-file.png` | 真实终端截图 |
| 图 5 缺 key 提示 | `docs/images/13-missing-key.png` | 真实终端截图 |
| 图 6 mock 跑测 | `docs/images/03-mock-run.png` | 真实终端截图 |
| 图 7 YAML 缩进 | `docs/images/12-yaml-error.png` | 真实终端截图 |
| 图 8 参数帮助 | `docs/images/10-args-help.png` | 真实终端截图 |
| 图 9 --out 传目录 | `docs/images/11-out-is-dir.png` | 真实终端截图 |
| 图 10 断点续跑 | `docs/images/04-resume.png` | 真实终端截图 |
| 图 11 强制重跑 | `docs/images/05-force-rerun.png` | 真实终端截图 |
| 图 12 结果 CSV | `docs/images/06-results-csv.png` | 真实终端截图 |
| 图 13 汇总 | `docs/images/07-summarize.png` | 真实终端截图 |
| 图 14 人工校准 | `docs/images/09-spotcheck-calibrate.png` | 真实终端截图 |
| 图 15 judge 补打 | `docs/images/08-judge-rescore.png` | 真实终端截图 |
| 图 16 文件被占用 | `docs/images/14-file-locked.png` | 真实终端截图 |

---

## License / 反馈

个人练手项目，用例和提示词都可以直接改。有问题欢迎在 Issues 里贴出 `run_id` 和 `results.csv` 对应那一行，复现最快。
