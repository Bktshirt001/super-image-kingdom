"""从「还没收完」的 JSON 里提取 segments 数组的字段。

流式生成时模型一段一段吐 JSON，完整解析要等到最后一个字符。
这里写一个很小的扫描器：只认 {"segments": [ {...}, {...} ]} 这种形状，
把已经出现的对象逐个取出来（字符串允许「还没写完」，就按已有部分返回），
供前端实时显示正在生成的旁白与台词。
"""

from __future__ import annotations

import json

_ESCAPES = {
    "n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\",
    "/": "/", "b": "\b", "f": "\f",
}


def _read_string(text: str, i: int) -> tuple[str, int, bool]:
    """text[i] 是开引号。返回 (内容, 下一个下标, 是否已闭合)。"""
    j = i + 1
    out: list[str] = []
    n = len(text)
    while j < n:
        ch = text[j]
        if ch == '"':
            return "".join(out), j + 1, True
        if ch == "\\":
            if j + 1 >= n:
                return "".join(out), n, False
            esc = text[j + 1]
            if esc == "u":
                if j + 6 > n:
                    return "".join(out), n, False
                try:
                    out.append(chr(int(text[j + 2:j + 6], 16)))
                except ValueError:
                    pass
                j += 6
                continue
            out.append(_ESCAPES.get(esc, esc))
            j += 2
            continue
        out.append(ch)
        j += 1
    return "".join(out), n, False


def scan_segments(text: str) -> list[dict]:
    """返回 segments 数组里已经出现的对象；内容可能是半截的。"""
    idx = text.find('"segments"')
    if idx < 0:
        return []
    i = text.find("[", idx)
    if i < 0:
        return []
    i += 1
    n = len(text)
    items: list[dict] = []
    while i < n:
        ch = text[i]
        if ch in " \t\r\n,":
            i += 1
            continue
        if ch == "]":
            break
        if ch != "{":
            i += 1
            continue
        cur: dict = {}
        i += 1
        while i < n:
            while i < n and text[i] in " \t\r\n,":
                i += 1
            if i >= n:
                break
            c = text[i]
            if c == "}":
                i += 1
                break
            if c != '"':
                i += 1
                continue
            key, i, closed = _read_string(text, i)
            if not closed:
                i = n
                break
            while i < n and text[i] in " \t\r\n":
                i += 1
            if i < n and text[i] == ":":
                i += 1
            while i < n and text[i] in " \t\r\n":
                i += 1
            if i >= n:
                break
            if text[i] == '"':
                val, i, closed = _read_string(text, i)
                cur[key] = val
                if not closed:
                    break
                continue
            start = i
            while i < n and text[i] not in ",}":
                i += 1
            raw = text[start:i].strip()
            try:
                cur[key] = json.loads(raw)
            except (json.JSONDecodeError, ValueError):
                cur[key] = raw
            if i < n and text[i] == "}":
                i += 1
                break
        if cur:
            items.append(cur)
        continue
    return items
