"""Resolve and update literal Moodle access settings without executing PHP."""

import re
import sys
import tarfile
from pathlib import Path
from urllib.parse import urlsplit

if __package__:
    from .restore_config import STRING, archived_config, decode
else:
    from restore_config import STRING, archived_config, decode


FLAGS = ("sslproxy", "reverseproxy")
FIELDS = ("wwwroot",) + FLAGS
TOKENS = re.compile(
    r"(?P<comment>//[^\r\n]*|\#[^\r\n]*|/\*.*?\*/)|"
    r"(?P<string>" + STRING.strip() + r")|"
    r"<\?php|\?>|<<<|\$[a-zA-Z_]\w*|[a-zA-Z_]\w*|->|\S", re.S
)


class ChooseProxy(ValueError):
    pass


def parse(content):
    tokens = [m for m in TOKENS.finditer(content) if not m["comment"]]
    fields = {}
    setup = []
    depth = 0
    for i, token in enumerate(tokens):
        word = token[0]
        previous = tokens[i - 1][0] if i else ""
        standalone = depth == 0 and previous in ("<?php", ";")
        if word in ("<<<", "`") or (word == "?>" and i != len(tokens) - 1):
            raise ValueError("Unsupported syntax in config.php")
        if word == "$CFG" and i + 1 < len(tokens) and tokens[i + 1][0] == "->":
            key, equals, value, end = (tokens[i + 2:i + 6] + [None] * 4)[:4]
            if key and key[0] in FIELDS:
                name = key[0]
                literal = value and (value["string"] if name == "wwwroot"
                                     else value[0].lower() in ("true", "false"))
                if (name in fields or not standalone or not equals or equals[0] != "="
                        or not literal or not end or end[0] != ";"):
                    fields[name] = None
                else:
                    fields[name] = value
            elif key and not re.fullmatch(r"[a-zA-Z_]\w*", key[0]):
                raise ValueError("Unsupported dynamic Moodle setting")
        if standalone and word.lower() in ("require", "require_once"):
            for operand in tokens[i + 1:]:
                if operand[0] == ";":
                    break
                if operand["string"] and operand[0][1:-1].endswith("/lib/setup.php"):
                    setup.append(token.start())
                    break
        if word in ("{", "(", "["):
            depth += 1
        elif word in ("}", ")", "]"):
            depth -= 1
    if setup:
        for name, value in fields.items():
            if value is not None and value.start() > setup[0]:
                fields[name] = None
    return fields, setup


def setting(fields, name, default=None):
    if name not in fields:
        return default
    value = fields[name]
    if value is None:
        raise ValueError("Expected a single literal Moodle setting: " + name)
    if name == "wwwroot":
        return decode(value[0])
    return "on" if value[0].lower() == "true" else "off"


def url_scheme(url, requested=False):
    if (not url or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url)
            or any(c in url for c in "\\?#") or (requested and url.endswith("/"))):
        raise ValueError("Invalid Moodle wwwroot")
    parsed = urlsplit(url)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username is not None or parsed.port == 0):
        raise ValueError("Invalid Moodle wwwroot")
    return parsed.scheme


def resolve(folder, webroot, new_url, ssl_mode, reverse_mode, has_db):
    if ssl_mode not in ("auto", "local", "archive", "direct", "tls"):
        raise ValueError("Invalid SSL proxy mode")
    if reverse_mode not in ("auto", "on", "off"):
        raise ValueError("Invalid reverse proxy mode")
    if new_url:
        url_scheme(new_url, requested=True)

    archived, setup = parse(archived_config(folder / "moodlecode.tar.gz"))
    archive_url = setting(archived, "wwwroot")
    archive_ssl, archive_reverse = (setting(archived, name, "off") for name in FLAGS)
    if any(name not in archived for name in FLAGS) and len(setup) != 1:
        raise ValueError("Expected one Moodle setup statement in archived config.php")

    config = webroot / "config.php"
    local = None
    if config.is_file() and not config.is_symlink():
        local, _ = parse(config.read_text(encoding="utf-8"))
    if ssl_mode == "local" and local is None:
        raise ValueError("Local Moodle config.php is required for local SSL proxy mode")
    if new_url:
        target_url = new_url
    elif not has_db and local is not None:
        target_url = setting(local, "wwwroot")
    else:
        target_url = archive_url
    scheme = url_scheme(target_url)

    reverse = reverse_mode
    if reverse_mode == "auto":
        reverse = setting(local, "reverseproxy", "off") if local is not None else archive_reverse

    if ssl_mode == "local":
        ssl = setting(local, "sslproxy", "off")
    elif ssl_mode == "archive":
        ssl = archive_ssl
    elif ssl_mode in ("direct", "tls"):
        ssl = "on" if ssl_mode == "tls" else "off"
    elif scheme == "http":
        ssl = "off"
    else:
        ssl = None
        if local is not None:
            try:
                if url_scheme(setting(local, "wwwroot")) == scheme:
                    ssl = setting(local, "sslproxy", "off")
            except ValueError:
                pass
        if ssl is None and archive_url and target_url.rstrip("/") == archive_url.rstrip("/"):
            ssl = archive_ssl
        if ssl is None:
            raise ChooseProxy()
    if scheme == "http" and ssl == "on":
        raise ValueError("SSL proxy requires HTTPS in Moodle wwwroot")
    return ssl, reverse


def apply_access(path, ssl, reverse):
    values = dict(zip(FLAGS, (ssl, reverse)))
    if any(value not in ("on", "off") for value in values.values()):
        raise ValueError("Invalid Moodle proxy flag")
    with path.open(encoding="utf-8", newline="") as stream:
        content = stream.read()
    fields, setup = parse(content)
    scheme = url_scheme(setting(fields, "wwwroot"))
    if scheme == "http" and ssl == "on":
        raise ValueError("SSL proxy requires HTTPS in Moodle wwwroot")
    changes = []
    missing = []
    newline = "\r\n" if "\r\n" in content else "\n"
    for name, flag in values.items():
        literal = "true" if flag == "on" else "false"
        if name in fields:
            setting(fields, name)
            start, end = fields[name].span()
            changes.append((start, end, literal))
        else:
            missing.append("$CFG->" + name + " = " + literal + ";" + newline)
    if missing:
        if len(setup) != 1:
            raise ValueError("Expected one Moodle setup statement in config.php")
        start = setup[0]
        changes.append((start, start, "".join(missing)))
    for start, end, value in sorted(changes, reverse=True):
        content = content[:start] + value + content[end:]
    checked, _ = parse(content)
    if any(setting(checked, key) != value for key, value in values.items()):
        raise ValueError("Could not verify staged Moodle proxy settings")
    with path.open("w", encoding="utf-8", newline="") as stream:
        stream.write(content)


def main():
    folder, webroot, new_url, ssl_mode, reverse_mode, has_db = sys.argv[1:]
    if has_db not in ("true", "false"):
        raise ValueError("Invalid database selection")
    print(*resolve(Path(folder), Path(webroot), new_url, ssl_mode, reverse_mode, has_db == "true"))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ChooseProxy:
        print("@PROXY|choose", file=sys.stderr)
        sys.exit(10)
    except (OSError, EOFError, ValueError, tarfile.TarError) as error:
        print("Cannot resolve Moodle access settings:", error, file=sys.stderr)
        sys.exit(5)
