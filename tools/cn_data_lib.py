"""Shared by the cn_data modules: the data directory, its JSON tables, Lua table literals.

CN_DATA names the directory that holds CN when it is not the data directory next to
this one, CN_DATA_EN the EN server directory with the capture of the Juus posts.
"""
import json
import os
from pathlib import Path
import re

REGIONS = Path(os.environ.get('CN_DATA') or Path(__file__).resolve().parents[1] / 'data')
CN = REGIONS / 'CN'
SERVER = CN / 'server'
EN_SERVER = Path(os.environ.get('CN_DATA_EN') or REGIONS / 'EN/server')


def warn(text):
    """Something a person should look at: an annotation of the run in GitHub Actions."""
    print(('::warning::' if os.environ.get('GITHUB_ACTIONS') else '  ') + text)


def save(file, text):
    """Writes a text with the line ends the file already has."""
    crlf = file.is_file() and b'\r\n' in file.read_bytes()
    file.write_text(text, encoding='utf-8', newline='\r\n' if crlf else '\n')


def load(name):
    """A client table, by id."""
    for folder in ('sharecfgdata', 'ShareCfg'):
        file = CN / folder / f'{name}.json'
        if file.is_file():
            table = json.loads(file.read_text(encoding='utf-8-sig'))
            if isinstance(table, list):
                return {row['id']: row for row in table}
            return {int(k): v for k, v in table.items() if k.lstrip('-').isdigit()}
    raise FileNotFoundError(name)


def write_rows(file, rows):
    """One row a line, as the client tables are stored."""
    lines = (f'"{k}":' + json.dumps(rows[k], ensure_ascii=False, sort_keys=True, separators=(',', ':'))
             for k in sorted(rows, key=int))
    file.write_bytes(('{\r\n' + ',\r\n'.join(lines) + '\r\n}\r\n').encode('utf-8'))


TOKEN = re.compile(r'\s*(?:--[^\n]*\n\s*)*("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?'
                   r'|[A-Za-z_][\w.]*|[{}\[\]=,;])', re.S)
ESCAPES = {'n': '\n', 't': '\t', 'r': '\r'}
WORDS = {'true': True, 'false': False, 'nil': None}


def lua_value(text, at):
    """The Lua literal at an offset and the offset behind it. It reads data and runs nothing."""
    def token(i):
        match = TOKEN.match(text, i)
        if not match:
            raise ValueError(f'not a Lua literal: {text[i:i + 60]!r}')
        return match[1], match.end()

    word, at = token(at)
    if word == '{':
        table, position = {}, 1
        while True:
            word, after = token(at)
            if word == '}':
                break
            if word in ',;':
                at = after
                continue
            if word == '[':
                key, at = lua_value(text, after)
                for expected in ']=':
                    word, at = token(at)
                    if word != expected:
                        raise ValueError(f'{expected} expected: {text[at - 30:at + 30]!r}')
                table[key], at = lua_value(text, at)
                continue
            if re.match(r'[A-Za-z_]', word) and word not in WORDS:
                equals, value = token(after)
                if equals == '=':
                    table[word], at = lua_value(text, value)
                    continue
            table[position], at = lua_value(text, at)
            position += 1
        if list(table) == list(range(1, len(table) + 1)):
            return list(table.values()), after
        return {str(k): v for k, v in table.items()}, after
    if word[0] in '"\'':
        return re.sub(r'\\(.)', lambda m: ESCAPES.get(m[1], m[1]), word[1:-1], flags=re.S), at
    if word in WORDS:
        return WORDS[word], at
    return (float(word) if re.search(r'[.eE]', word) else int(word)), at


def lua_rows(root, name):
    """The rows of pg.base.<name>, from whichever of the dump's table files hold them."""
    rows = {}
    files = [root / 'sharecfg' / f'{name}.lua']
    files += sorted(p for p in (root / 'sharecfgdata').glob(f'{name}*.lua')
                    if re.fullmatch(re.escape(name) + r'(?:_\d+)?\.lua', p.name))
    for file in filter(Path.is_file, files):
        text = file.read_text(encoding='utf-8-sig')
        for match in re.finditer(r'(?m)^\s*(?:_G\.)?pg\.base\.' + name + r'\[(\d+)\] = ', text):
            rows[match[1]], _ = lua_value(text, match.end())
    return rows
