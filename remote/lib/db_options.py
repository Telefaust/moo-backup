"""Literal Moodle DB settings and MySQL option files shared by backup and restore."""

import re
import sys
from pathlib import Path

FIELDS = ("dbhost", "dbname", "dbuser", "dbpass")
STRING = r"""'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*" """
TOKEN = re.compile(
    r"//[^\n]*|\#[^\n]*|/\*.*?\*/|"
    r"\$CFG\s*->\s*(?P<key>\w+)\s*=\s*(?P<value>" + STRING.strip() + r")\s*;|"
    + STRING.strip(), re.S
)


def literals(content):
    result = {}
    for m in TOKEN.finditer(content):
        key = m["key"]
        if not key:
            continue
        if key in result:
            result[key] = None
        else:
            result[key] = m
    return result


def decode(value):
    if not value.startswith(("'", '"')):
        raise ValueError("Expected a literal string")
    if value[0] == "'":
        return re.sub(r"\\(['\\])", r"\1", value[1:-1])
    if re.search(r'(?<!\\)\$[\w{]|\\[^"\\$]', value[1:-1]):
        raise ValueError("Use literal DB settings or explicit overrides")
    return re.sub(r'\\(["\\$])', r"\1", value[1:-1])


LEX = re.compile(
    r"(?P<comment>//[^\n]*|\#[^\n]*|/\*.*?\*/)|" + STRING.strip() +
    r"|<\?php|\$CFG\b|->|=>|\w+|\S", re.S
)
OPTIONS = ("dbport", "dbsocket")


def validate(port, socket):
    if port and (not re.fullmatch("[0-9]{1,5}", port) or not 1 <= int(port) <= 65535):
        raise ValueError("Invalid database port")
    if socket and (not socket.startswith("/") or re.search(r"[\0\r\n]", socket) or port):
        raise ValueError("Invalid or conflicting database socket")
    return port, socket


def endpoint(content, replacement=None):
    """Read or patch simple PHP arrays. Reject computed or ambiguous settings."""
    tokens = [m for m in LEX.finditer(content) if not m["comment"]]
    words = [m[0] for m in tokens] + [""] * 6
    fields = {}
    anchor = None
    array = False
    changes = []

    def record(key, index):
        if key not in OPTIONS:
            return
        if key in fields:
            raise ValueError("Duplicate database option")
        value = words[index]
        if value.lower() in ("false", "null", "0"):
            value = ""
        elif value.startswith(("'", '"')):
            value = decode(value)
        elif not value.isdecimal() or value.startswith("0"):
            raise ValueError("Dynamic database option")
        fields[key] = value
        if replacement is not None:
            changes.append((*tokens[index].span(), php_string(replacement[OPTIONS.index(key)])))

    for i, token in enumerate(tokens):
        if words[i:i+3] != ["$CFG", "->", "dboptions"]:
            continue
        if i and words[i-1] not in (";", "<?php"):
            raise ValueError("Conditional database options")
        j = i + 3
        if words[j] == "[" and words[j+2:j+4] == ["]", "="] and words[j+5] == ";":
            record(decode(words[j+1]), j+4)
            anchor = tokens[j+5].end()
            continue
        if fields or array or words[j] != "=":
            raise ValueError("Unsupported database options")
        array = True
        j += 1
        if words[j].lower() == "array":
            j += 1
            close = ")"
            if words[j] != "(":
                raise ValueError("Expected array")
        elif words[j] == "[":
            close = "]"
        else:
            raise ValueError("Expected literal database options")
        j += 1
        while words[j] != close:
            if words[j+1] != "=>" or words[j+3] not in (",", close):
                raise ValueError("Expected flat database options")
            record(decode(words[j]), j+2)
            j += 3
            if words[j] == ",":
                j += 1
        if words[j+1] != ";":
            raise ValueError("Computed database options")
        anchor = tokens[j+1].end()
    current = validate(*(fields.get(key, "") for key in OPTIONS))
    if replacement is None:
        return current
    validate(*replacement)
    missing = {k: v for k, v in zip(OPTIONS, replacement) if v and k not in fields}
    if missing:
        if anchor is None:
            anchor = literals(content)["dbhost"].end()
        changes.append((anchor, anchor, "".join(
            "\n$CFG->dboptions['" + k + "'] = " + php_string(v) + ";" for k, v in missing.items())))
    for start, end, value in sorted(changes, reverse=True):
        content = content[:start] + value + content[end:]
    if endpoint(content) != replacement:
        raise ValueError("Database options mismatch")
    return content


def php_string(value):
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def defaults(host, user, password, port="", socket=""):
    validate(port, socket)
    if not host or not user or (socket and host != "localhost"):
        raise ValueError("Invalid database host, socket or user")
    settings = dict(host=host, user=user, password=password)
    if socket:
        settings.update(protocol="socket", socket=socket)
    if port:
        settings.update(protocol="tcp", port=port)
    lines = ["[client]"]
    for key, value in settings.items():
        if re.search(r"[\r\n\0]", value):
            raise ValueError("Invalid database option")
        lines.append(key + '="' + value.replace("\\", "\\\\").replace('"', '\\"') + '"')
    return "\n".join(lines) + "\n"


def main():
    if sys.argv[1] == "read":
        content = Path(sys.argv[2]).read_text(encoding="utf-8")
        matches = literals(content)
        values = [decode(matches[key]["value"]) for key in FIELDS]
        values.extend(endpoint(content))
        defaults(values[0], *values[2:])
        if not values[1] or values[1].startswith("-") or re.search(r"[\r\n\0]", values[1]):
            raise ValueError("Invalid database name")
        sys.stdout.buffer.write(("\0".join(values) + "\0").encode())
    elif sys.argv[1] == "write":
        host, user, port, socket = sys.argv[2:]
        sys.stdout.buffer.write(defaults(host, user, sys.stdin.buffer.read().decode(), port, socket).encode())
    else:
        raise ValueError("Unknown operation")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        sys.exit("Invalid DB settings. Check literal credentials, dbport and dbsocket.")
