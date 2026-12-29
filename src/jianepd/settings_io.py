"""설정 파일(TOML) 쓰기. 표준 라이브러리에는 TOML 읽기(`tomllib`)만 있어 쓰기를 여기서 한다.

다루는 값: 문자열, 정수, 실수, 참거짓, 날짜(날짜·시각 포함), 배열, 표, 표 배열. `dumps`가 만든 글을 `tomllib`으로
다시 읽으면 같은 값이다. 주석은 값이 아니라서 다시 쓰면 남지 않는다.

- `dumps(data)`: dict를 TOML 글로.
- `write(path, data)`: 임시 파일에 쓴 뒤 바꿔치기한다(쓰다 끊겨도 있던 파일이 깨지지 않는다).
- `read(path)`: 파일을 읽는다(없으면 빈 dict).
"""

from __future__ import annotations

import datetime as dt
import math
import os
import re
import tomllib
from pathlib import Path
from typing import Any, Mapping

_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
_ESCAPES = {"\\": "\\\\", '"': '\\"', "\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f", "\r": "\\r"}


class TomlWriteError(TypeError):
    """TOML로 쓸 수 없는 값(None, 모르는 형식, 글이 아닌 키)."""


def _string(text: str) -> str:
    out = []
    for ch in text:
        if ch in _ESCAPES:
            out.append(_ESCAPES[ch])
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04X}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _key(key: Any) -> str:
    if not isinstance(key, str):
        raise TomlWriteError(f"TOML 키는 글이어야 한다: {key!r}")
    return key if _BARE_KEY.fullmatch(key) else _string(key)


def _float(value: float) -> str:
    if math.isnan(value):
        return "nan"
    if math.isinf(value):
        return "inf" if value > 0 else "-inf"
    return repr(value)  # 정수 꼴 실수는 "3.0", 큰 값은 "1e+16"(둘 다 TOML 실수)


def _value(value: Any, where: str) -> str:
    """한 줄 값(표는 한 줄 표 `{…}`로 쓴다: 배열 안에 다른 값과 섞여 있을 때만 여기로 온다)."""
    if isinstance(value, bool):  # bool은 int의 하위 형식이라 먼저 본다
        return "true" if value else "false"
    if isinstance(value, str):
        return _string(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return _float(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_value(v, where) for v in value) + "]"
    if isinstance(value, Mapping):
        return "{" + ", ".join(f"{_key(k)} = {_value(v, where)}" for k, v in value.items()) + "}"
    raise TomlWriteError(f"TOML로 쓸 수 없는 값({where}): {value!r}")


def _is_table_array(value: Any) -> bool:
    return isinstance(value, (list, tuple)) and len(value) > 0 and all(isinstance(v, Mapping) for v in value)


def _emit(table: Mapping[str, Any], path: tuple[str, ...], lines: list[str]) -> None:
    """표 하나: 값 줄을 먼저 쓰고, 하위 표(`[a.b]`)와 표 배열(`[[a.b]]`)을 뒤에 쓴다."""
    later: list[tuple[str, Any]] = []
    for key, value in table.items():
        if isinstance(value, Mapping) or _is_table_array(value):
            later.append((key, value))
        else:
            lines.append(f"{_key(key)} = {_value(value, '.'.join((*path, str(key))))}")
    for key, value in later:
        sub = (*path, key)
        name = ".".join(_key(k) for k in sub)
        for item, header in ([(value, f"[{name}]")] if isinstance(value, Mapping) else
                             [(v, f"[[{name}]]") for v in value]):
            if lines:
                lines.append("")
            lines.append(header)
            _emit(item, sub, lines)


def dumps(data: Mapping[str, Any]) -> str:
    """dict를 TOML 글로 바꾼다. 쓸 수 없는 값이 있으면 `TomlWriteError`."""
    if not isinstance(data, Mapping):
        raise TomlWriteError(f"최상위는 표여야 한다: {data!r}")
    lines: list[str] = []
    _emit(data, (), lines)
    return "\n".join(lines) + "\n" if lines else ""


def write(path: Path | str, data: Mapping[str, Any]) -> Path:
    """`data`를 TOML 파일로 쓴다(폴더가 없으면 만든다). 쓴 글을 다시 읽어 같은 값인지 확인한 뒤 바꿔치기한다."""
    path = Path(path)
    text = dumps(data)
    if tomllib.loads(text) != _plain(data):
        raise TomlWriteError(f"쓴 글을 다시 읽은 값이 다르다: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)
    return path


def _plain(value: Any) -> Any:
    """비교용: Mapping은 dict로, 튜플은 list로."""
    if isinstance(value, Mapping):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def read(path: Path | str) -> dict[str, Any]:
    """TOML 파일을 읽는다. 파일이 없으면 빈 dict."""
    path = Path(path)
    if not path.is_file():
        return {}
    with open(path, "rb") as f:
        return tomllib.load(f)
