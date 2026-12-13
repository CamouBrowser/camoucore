"""JSON text with the bytes the launchers have always written.

identity_salt() hashes this text, so a saved identity keeps its fonts, voices
and GPU only while the bytes stay the same. They were orjson's, whose number
format json.dumps does not share; orjson itself has unpatched vulnerabilities
(camoucore#47).
"""

import json
import re
from typing import Any, Callable, Optional

# A string, to step over it; a number below 1e-4, which json.dumps writes as
# 9e-05 and orjson as 0.00009 or 9e-6; and a non-finite one.
_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|(\d)(?:\.(\d+))?e-0(\d)|-?Infinity|NaN')


def _orjson_number(match: 're.Match[str]') -> str:
    whole, fraction, exponent = match.groups()
    if exponent is None:
        return match[0] if match[0].startswith('"') else 'null'
    if exponent == '5':
        return f"0.0000{whole}{fraction or ''}"
    return f"{whole}{'.' + fraction if fraction else ''}e-{exponent}"


def _string_keys(value: Any) -> Any:
    """`value` with every key as JSON writes it, so that keys sort as text."""
    if isinstance(value, dict):
        return {
            key if isinstance(key, str) else json.dumps(key).strip('"'): _string_keys(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_string_keys(item) for item in value]
    return value


def dumps(value: Any, sort_keys: bool = False, default: Optional[Callable[[Any], Any]] = None) -> str:
    """`value` as compact JSON. Raises TypeError or ValueError for one JSON cannot hold."""
    if sort_keys:
        value = _string_keys(value)
    text = json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=sort_keys, default=default)
    text.encode('utf-8')  # A lone surrogate is refused here, not by whatever writes the text.
    return _TOKEN.sub(_orjson_number, text)
