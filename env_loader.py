"""稳健的 .env 加载工具。

依次尝试三个位置（先到先得，已有非空环境变量优先）：
  1. 脚本所在目录（agent-eval-kit/.env）
  2. 配置文件所在目录（--config 指向的目录，默认同上）
  3. 当前工作目录（从任意目录运行时的兜底）

处理了 Windows 常见的踩坑点：
  - 记事本保存的 UTF-8 BOM：用 utf-8-sig 读取，BOM 不会粘到变量名上；
  - 环境里已存在同名但值为空的变量：视作未设置，允许 .env 覆盖；
  - 没装 python-dotenv 时的降级解析（纯标准库）。
"""
from __future__ import annotations

import os
import re
from pathlib import Path

_LOADED_FILES: list[Path] = []


def _parse_simple(path: Path) -> dict:
    """不依赖 python-dotenv 的极简解析：KEY=VALUE、# 注释、成对引号。"""
    values: dict = {}
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return values
    for raw in text.splitlines():
        line = raw.strip().lstrip("\ufeff")
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        else:
            value = re.split(r"\s+#", value, 1)[0].strip()
        if key:
            values[key] = value
    return values


def _read_env_file(path: Path) -> dict:
    try:
        from dotenv import dotenv_values

        return {k: v for k, v in dotenv_values(path, encoding="utf-8-sig").items() if k}
    except ImportError:
        return _parse_simple(path)
    except Exception:
        return _parse_simple(path)


def _apply_file(path: Path) -> list:
    applied = []
    for key, value in _read_env_file(path).items():
        key = str(key).strip().lstrip("\ufeff")
        if not key or value is None:
            continue
        # 空字符串视作未设置，避免 shell 里先 set 了空值导致 .env 被忽略
        if not os.environ.get(key):
            os.environ[key] = str(value).strip()
            applied.append(key)
    return applied


def find_env_files(*dirs) -> list:
    """返回按优先级排序、去重后的 .env 路径（存在的才算）。"""
    seen: list[Path] = []
    for directory in dirs:
        if directory is None:
            continue
        path = (Path(directory) / ".env").expanduser()
        try:
            path = path.resolve()
        except OSError:
            continue
        if path.is_file() and path not in seen:
            seen.append(path)
    return seen


def load_env_files(*dirs) -> list:
    """加载所有能找到的 .env，返回本次累计成功识别的文件列表。"""
    for path in find_env_files(*dirs):
        _apply_file(path)
        if path not in _LOADED_FILES:
            _LOADED_FILES.append(path)
    return list(_LOADED_FILES)


def missing_key_message(env_name: str) -> str:
    """缺少 key 时的可操作提示，带上已尝试过的 .env 路径。"""
    if _LOADED_FILES:
        tried = "、".join(str(p) for p in _LOADED_FILES)
    else:
        tried = "没有找到 .env 文件"
    return (
        f"环境变量 {env_name} 未设置（已尝试加载：{tried}）。\n"
        f"  1) 在项目根目录 .env 里写一行：{env_name}=你的key（可参考 .env.example）\n"
        f"  2) 或在 PowerShell 里执行：$env:{env_name}=\"你的key\"，然后重跑\n"
        f"  提示：.env 用 UTF-8 保存，key 两侧不要加空格或中文引号"
    )
