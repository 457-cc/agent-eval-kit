# 错误对照表

按「报错原文 → 原因 → 处理」组织。截图均来自本项目实跑（Windows PowerShell）。

---

## 1. Key / 鉴权类

### 1.1 环境变量未设置

```
跳过模型 glm-5.3-flash：环境变量 ZHIPU_API_KEY 未设置（已尝试加载：没有找到 .env 文件）。
  1) 在项目根目录 .env 里写一行：ZHIPU_API_KEY=你的key（可参考 .env.example）
  2) 或在 PowerShell 里执行：$env:ZHIPU_API_KEY="你的key"，然后重跑
没有可执行的任务（检查 API key 环境变量）。
```

**原因**：`.env` 不存在 / 变量名为空 / 变量名拼错 / 文件不在三个搜索路径内。

**处理**：

1. 确认 `.env` 在 `agent-eval-kit/` 根目录（和 `run_eval.py` 同级）。
2. 确认行格式是 `ZHIPU_API_KEY=sk-xxx`：不要空格、不要中文引号、不要写成 `export`+中文。
3. 启动日志里找 `已加载 .env：<绝对路径>`，路径不对就是找错文件了。
4. 搜索顺序：脚本目录 → `--config` 所在目录 → 当前工作目录。

### 1.2 BOM / 编码导致变量名读不到

**现象**：`.env` 里明明写了 key，仍报「未设置」。

**原因**：记事本存成「UTF-8 带 BOM」，变量名前面多了不可见字符。

**处理**：本项目统一用 `utf-8-sig` 读取，BOM 会被自动去掉；如果你改过读取逻辑或用了别的脚本，请另存为「UTF-8 无 BOM」。

### 1.3 shell 里设了空值，`.env` 不生效

**现象**：`$env:ZHIPU_API_KEY=""` 之后再跑，仍然报未设置。

**原因**：空字符串被视作未设置，允许 `.env` 覆盖；但如果你在 `.env` 里也留空，就仍然没有值。

**处理**：把 `.env` 里对应行填上真实 key。

### 1.4 `Error code: 401`

**原因**：key 无效、已删除、或 `base_url` 与该 key 所属平台不一致。

**处理**：重新复制 key；确认 `config.yaml` 里该模型的 `base_url` 是 `https://open.bigmodel.cn/api/paas/v4`（智谱）。

### 1.5 `Error code: 404` / 模型不存在

**原因**：`config.yaml` 的 `model` 与接口要求的模型 ID 不一致（例如把展示名当成了 ID）。

**处理**：按控制台「API 文档」里的 ID 改 `model:` 那一行，例如 `glm-5.3-flash`；只改配置，不用改代码。模型名大小写会被统一转小写。

---

## 2. 用例 YAML 类

### 2.1 缩进错误

```
用例文件有误：mapping values are not allowed here
  in "<unicode string>", line 5, column 14:
         criteria:
                 ^
```

**原因**：同级字段没对齐，`criteria` 多缩进或少缩进了一格。

**处理**：把空格渲染出来看，一眼就能发现：

```powershell
Get-Content cases/cases.yaml | ForEach-Object { $_ -replace " ", "·" }
```

### 2.2 缺必填字段 / ID 重复

```
用例文件有误：第 7 条用例缺少必填字段 input
用例文件有误：case_id 重复：case-003
```

**处理**：`case_id`、`scenario`、`input` 三个必填；`case_id` 全局唯一。

### 2.3 `criteria` 写成列表

```
用例文件有误：case-001 的 criteria 必须是字典
```

**处理**：`criteria` 下面是键值对（`mode`、`must_contain` …），不是 `-` 列表。

### 2.4 正则写不出效果

- YAML 里正则建议用**单引号**：`regex: '(?m)^\s*1[.、].*'`，避免反斜杠被 YAML 转义。
- 正则非法时该检查项直接记 ✗，`rule_detail` 会写「正则非法（原因）」。

---

## 3. 文件 / 路径类

### 3.1 `--out` 传了目录

```
PermissionError: [Errno 13] Permission denied: '...\results\demo-mock'
```

**原因**：`--out` 是文件路径，传目录会被当成文件打开。

**处理**：`--out results/demo-mock/results.csv`。

### 3.2 CSV 被 Excel / 预览工具占用

```
PermissionError: [Errno 13] Permission denied: '...\results\demo-mock\results.csv'
```

**原因**：CSV 正在 Excel 或资源管理器预览窗格里打开。

**处理**：关掉占用程序；或先复制一份再分析（`Copy-Item results.csv results.copy.csv`）。

### 3.3 `结果文件不存在`

**原因**：`--results` 路径写错，或该次跑测没有产出（例如都因缺 key 被跳过）。

**处理**：确认 `--out` 写过什么路径，`summarize.py --results` 要用同一个文件。

### 3.4 轨迹文件找不到

```
跳过 case-001：找不到轨迹文件 results/.../trajectories/xxx.json
```

**原因**：`results/*/trajectories/` 被删了（该目录被 `.gitignore` 忽略，`git clean` 会清掉）。

**处理**：重新跑那几条用例；`judge.py` 补打必须依赖轨迹文件。

---

## 4. 接口 / 额度类

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `429` / `rate limit` / `Too Many Requests` | 并发超限或触发频率限制 | `--concurrency 1`，把 `run.timeout` 调大；隔一会儿再跑 |
| 单条用例 `error` 列有超时 | 请求超时 | 调大 `config.yaml` 的 `run.timeout` / `judge.timeout` |
| `judge_mode=heuristic` 很多 | judge 调用失败，降级为启发式 | 看 `judge_reason` 里的原始错误；修好后 `python judge.py --all` 重打 |
| judge 返回非 JSON | 模型没按格式输出 | 程序会先去掉 ```json 包裹再抠 JSON；仍失败则降级。可换更强的 judge 模型 |

---

## 5. 环境类（Windows）

| 现象 | 处理 |
| --- | --- |
| `python` 不是内部或外部命令 | 装 Python 并勾选 Add to PATH；或临时在「设置 → 应用 → 高级应用设置 → 应用执行别名」关掉 Microsoft Store 的 python 别名 |
| 无法加载 `Activate.ps1`，禁止运行脚本 | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` 后重开终端 |
| `pip` 能跑但装到了别的解释器 | 统一用 `python -m pip install ...` |
| 中文输出乱码 | 用 Windows Terminal / PowerShell 7；脚本启动时会切到 UTF-8 输出 |
| 终端里表格错行 | 拉宽窗口，或改用 `Format-List` / 直接把 CSV 拖进 Excel |

---

## 6. 结果看着不对时

| 现象 | 排查方向 |
| --- | --- |
| `pass_rate` 比预期低，但 `rule_detail` 全 ✓ | 看 `judge_overall` 是否低于阈值（用例或全局 `pass_threshold`） |
| 规则断言全 ✗，人看着答案是对的 | `must_contain` 写太死（空格/标点/全半角）；改成 `mode: judge` 或放宽关键词 |
| `avg_judge` 特别高但人工觉得一般 | 同模型自评偏乐观；换 judge 模型后 `python judge.py --all` 重打，并做人工校准 |
| `passed` 有空值 | 该行 judge 未抽样且规则也未配置（`mode=judge` 时常见），跑 `judge.py` 补打即可 |
| `cost` 全是 0 | 智谱条目价格填的是 0（赠送额度内）；换付费模型时按官网填单价 |
