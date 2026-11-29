"""Reading and writing Lua table literals, the format of repos.cfg and programs.cfg.

Only data is supported: tables, strings, numbers, booleans and nil, with comments. That's all those files hold,
and all OpenComputers' serialization library writes.
"""

import math
import re

__all__ = ["LuaError", "loads", "dumps"]


class LuaError(ValueError):
    def __init__(self, message, text=None, pos=None):
        if text is not None and pos is not None:
            line = text.count("\n", 0, pos) + 1
            message = f"line {line}: {message}"
        super().__init__(message)


_NUMBER = re.compile(r"0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_LONG_OPEN = re.compile(r"\[(=*)\[")
_ESCAPES = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v",
            "\\": "\\", '"': '"', "'": "'", "\n": "\n"}


class _Parser:
    def __init__(self, text):
        self.text = text
        self.pos = 0

    def error(self, message):
        raise LuaError(message, self.text, self.pos)

    def skip(self):
        text = self.text
        while self.pos < len(text):
            c = text[self.pos]
            if c in " \t\r\n\f\v":
                self.pos += 1
            elif text.startswith("--", self.pos):
                self.pos += 2
                long = _LONG_OPEN.match(text, self.pos)
                if long:
                    self.long_string(long)
                else:
                    end = text.find("\n", self.pos)
                    self.pos = len(text) if end < 0 else end + 1
            else:
                break

    def peek(self, token):
        self.skip()
        return self.text.startswith(token, self.pos)

    def expect(self, token):
        if not self.peek(token):
            self.error(f"expected '{token}'")
        self.pos += len(token)

    def long_string(self, match):
        close = "]" + match.group(1) + "]"
        start = match.end()
        end = self.text.find(close, start)
        if end < 0:
            self.error("unfinished long string or comment")
        self.pos = end + len(close)
        value = self.text[start:end]
        # A newline right after the opening bracket isn't part of the string.
        return value[1:] if value.startswith("\n") else value

    def string(self, quote):
        self.pos += 1
        out = []
        text = self.text
        while True:
            if self.pos >= len(text):
                self.error("unfinished string")
            c = text[self.pos]
            if c == quote:
                self.pos += 1
                return "".join(out)
            if c == "\n":
                self.error("unfinished string")
            if c != "\\":
                out.append(c)
                self.pos += 1
                continue
            self.pos += 1
            e = text[self.pos] if self.pos < len(text) else ""
            if e in _ESCAPES:
                out.append(_ESCAPES[e])
                self.pos += 1
            elif e.isdigit():
                digits = re.match(r"\d{1,3}", text[self.pos:]).group(0)
                out.append(chr(int(digits)))
                self.pos += len(digits)
            elif e == "x":
                out.append(chr(int(text[self.pos + 1:self.pos + 3], 16)))
                self.pos += 3
            elif e == "z":
                self.pos += 1
                while self.pos < len(text) and text[self.pos].isspace():
                    self.pos += 1
            else:
                self.error(f"invalid escape '\\{e}'")

    def value(self):
        self.skip()
        text = self.text
        if self.pos >= len(text):
            self.error("unexpected end of file")
        c = text[self.pos]
        if c == "{":
            return self.table()
        if c in "\"'":
            return self.string(c)
        long = _LONG_OPEN.match(text, self.pos)
        if long:
            return self.long_string(long)
        sign = 1
        if c == "-":
            sign = -1
            self.pos += 1
            self.skip()
        number = _NUMBER.match(text, self.pos)
        if number:
            self.pos = number.end()
            literal = number.group(0)
            if literal[:2].lower() == "0x":
                return sign * int(literal, 16)
            parsed = float(literal)
            return sign * (int(parsed) if parsed.is_integer() and not re.search(r"[.eE]", literal) else parsed)
        if sign < 0:
            self.error("expected a number")
        name = _NAME.match(text, self.pos)
        if name:
            word = name.group(0)
            self.pos = name.end()
            if word == "true":
                return True
            if word == "false":
                return False
            if word == "nil":
                return None
            if word == "math" and self.peek(".huge"):
                self.pos += len(".huge")
                return math.inf
            self.error(f"unexpected name '{word}' (only data is allowed)")
        self.error(f"unexpected character '{c}'")

    def table(self):
        self.expect("{")
        result = {}
        index = 1
        while not self.peek("}"):
            if self.peek("["):
                long = _LONG_OPEN.match(self.text, self.pos)
                if long:
                    value = self.long_string(long)
                    result[index] = value
                    index += 1
                else:
                    self.pos += 1
                    key = self.value()
                    self.expect("]")
                    self.expect("=")
                    result[key] = self.value()
            else:
                self.skip()
                name = _NAME.match(self.text, self.pos)
                after = name and self.text[name.end():].lstrip()
                if name and after.startswith("=") and not after.startswith("=="):
                    self.pos = name.end()
                    self.expect("=")
                    result[name.group(0)] = self.value()
                else:
                    result[index] = self.value()
                    index += 1
            if self.peek(",") or self.peek(";"):
                self.pos += 1
            elif not self.peek("}"):
                self.error("expected ',' or '}'")
        self.expect("}")
        # Drop nil values, like Lua does.
        return {k: v for k, v in result.items() if v is not None}


def loads(text):
    """The value of a Lua data literal, tables as dicts (array parts keyed by ints from 1)."""
    if text.startswith("﻿"):
        text = text[1:]
    parser = _Parser(text)
    value = parser.value()
    parser.skip()
    if parser.pos != len(text):
        parser.error("unexpected text after the value")
    return value


def _quote(s):
    out = ['"']
    for c in s:
        if c == "\\":
            out.append("\\\\")
        elif c == '"':
            out.append('\\"')
        elif c == "\n":
            out.append("\\n")
        elif c == "\r":
            out.append("\\r")
        elif c == "\t":
            out.append("\\t")
        elif ord(c) < 32 or ord(c) == 127:
            out.append(f"\\{ord(c):03d}")
        else:
            out.append(c)
    out.append('"')
    return "".join(out)


def _key(k):
    if isinstance(k, str) and _NAME.fullmatch(k) and k not in _KEYWORDS:
        return k
    return f"[{dumps(k)}]"


_KEYWORDS = {"and", "break", "do", "else", "elseif", "end", "false", "for", "function", "goto", "if", "in", "local",
             "nil", "not", "or", "repeat", "return", "then", "true", "until", "while"}


def dumps(value, indent=None, _level=0):
    """A Lua literal for a value; keys sorted, so output is stable. With an indent, one entry per line."""
    if value is None:
        return "nil"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isinf(value):
            return "math.huge" if value > 0 else "-math.huge"
        return repr(value)
    if isinstance(value, str):
        return _quote(value)
    if isinstance(value, (list, tuple)):
        value = {i + 1: v for i, v in enumerate(value)}
    if isinstance(value, dict):
        if not value:
            return "{}"
        keys = sorted(value, key=lambda k: (not isinstance(k, int), k if isinstance(k, int) else str(k)))
        items = [f"{_key(k)}={dumps(value[k], indent, _level + 1)}" for k in keys]
        if indent is None:
            return "{" + ",".join(items) + "}"
        pad = " " * (indent * (_level + 1))
        return "{\n" + ",\n".join(pad + item for item in items) + "\n" + " " * (indent * _level) + "}"
    raise TypeError(f"can't write {type(value).__name__} as Lua")
