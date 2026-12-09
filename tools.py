"""被测 agent 可用的内置工具。

工具集刻意保持精简：计算器 + 时间 + 只读文件（限定在 data/ 目录内）。
这样既能考察工具调用能力，又不会因为开放 shell / 网络带来安全风险。
要增加工具：在本文件写实现 -> 加入 TOOL_SCHEMAS -> 在 dispatch 里分支即可。
"""
from __future__ import annotations

import ast
import json
import operator
from datetime import datetime
from pathlib import Path

DATA_DIR = (Path(__file__).resolve().parent / "data").resolve()
MAX_FILE_BYTES = 20000

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "calculator",
            "description": "计算四则运算表达式，支持 + - * / // % ** 和括号，用于需要精确数值的场景。",
            "parameters": {
                "type": "object",
                "properties": {
                    "expression": {"type": "string", "description": "要计算的表达式，例如 (128*37+96)/2"},
                },
                "required": ["expression"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "count_chars",
            "description": "统计一段文字的字符数（不含空格），用于需要字数统计的场景。",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "要统计的文字"},
                },
                "required": ["text"],
            },
        },
    },

    {
        "type": "function",
        "function": {
            "name": "current_time",
            "description": "获取当前日期与时间（本地时区），用于涉及时效的问题。",
            "parameters": {
                "type": "object",
                "properties": {
                    "timezone": {"type": "string", "description": "时区名，默认 Asia/Shanghai"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "列出 data/ 目录下的所有文件（相对路径）。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取 data/ 目录下的文本文件（txt/md/csv/json），返回文件内容。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "相对 data/ 的路径，例如 employee.csv"},
                },
                "required": ["path"],
            },
        },
    },
]

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        return _BIN_OPS[type(node.op)](_eval_node(node.left), _eval_node(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand))
    raise ValueError("表达式包含不支持的操作")


def calculator(expression: str) -> str:
    if not expression.strip():
        raise ValueError("表达式为空")
    value = _eval_node(ast.parse(expression, mode="eval"))
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return f"{expression} = {value}"


def count_chars(text: str) -> str:
    n = len("".join(text.split()))
    return f"共 {n} 个字符（不含空格）"



def current_time(timezone: str = "Asia/Shanghai") -> str:
    try:
        from zoneinfo import ZoneInfo

        now = datetime.now(ZoneInfo(timezone or "Asia/Shanghai"))
    except Exception:
        now = datetime.now()
    return now.strftime("%Y-%m-%d %H:%M:%S %Z")


def _resolve(path_str: str) -> Path:
    p = Path(path_str)
    target = (p if p.is_absolute() else DATA_DIR / p).resolve()
    if target != DATA_DIR and DATA_DIR not in target.parents:
        raise ValueError("只允许读取 data/ 目录内的文件")
    return target


def list_files() -> str:
    if not DATA_DIR.exists():
        return "data/ 目录不存在"
    files = sorted(p.relative_to(DATA_DIR).as_posix() for p in DATA_DIR.rglob("*") if p.is_file())
    return "\n".join(files) if files else "data/ 目录为空"


def read_file(path: str) -> str:
    target = _resolve(path)
    if not target.is_file():
        raise ValueError(f"文件不存在：{path}")
    if target.stat().st_size > MAX_FILE_BYTES:
        raise ValueError(f"文件超过 {MAX_FILE_BYTES} 字节，请改用其他方式")
    return target.read_text(encoding="utf-8", errors="replace")


def dispatch(name: str, arguments) -> str:
    """执行工具调用。arguments 允许是 JSON 字符串或 dict（不同厂商返回格式不一致）。"""
    args = arguments
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except json.JSONDecodeError:
            args = {}
    if not isinstance(args, dict):
        args = {}
    try:
        if name == "calculator":
            return calculator(str(args.get("expression", "")))
        if name == "current_time":
            return current_time(str(args.get("timezone", "Asia/Shanghai")))
        if name == "list_files":
            return list_files()
        if name == "read_file":
            return read_file(str(args.get("path", "")))
        if name == "count_chars":
            return count_chars(str(args.get("text","")))
        return f"未知工具：{name}"
        
    except Exception as exc:  # 工具报错也要回传给模型，考察其纠错能力
        return f"工具执行失败：{exc}"
