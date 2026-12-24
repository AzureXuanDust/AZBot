"""The parts of data/CN/server that BWIKI states outright, for cn_data.py wiki.

Every value is matched to an id of the CN client tables before it is written; what
does not match is reported and left as it was. Nothing is ever removed.
"""
import difflib
import hashlib
import json
from pathlib import Path
import random
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

import cn_data_juus as juus
from cn_data_lib import SERVER, load, save, warn

API = 'https://wiki.biligame.com/blhx/api.php'
HEADERS = {'User-Agent': 'cn-data-check/1.0'}
CACHE = Path(__file__).resolve().parents[1] / '.cache/cn-wiki'
PAUSE = (6, 6)  # seconds between requests, from and to: the wiki answers 567 to a client that asks too often
FRESH = 6 * 3600  # what was read this recently is not asked for again
BATCH = 10  # titles a request: Chinese titles make long addresses
REVIEWED = SERVER / 'wiki_revisions.json'
# Pages behind the files a person has to read them for: the tool only tells when they change.
WATCHED = {
    '指挥喵': 'meowfficer_times.json, meowfficer_talents.json, cattery_play_awards.json',
    '科技箱': 'drop_packs.json (tech boxes)',
    '每日挑战': 'daily_awards.json',
    '战斗评分': 'battle_exp.json',
    '心情': 'battle_exp.json',
    '公式合集': 'battle_exp.json, meowfficer_battle_exp.json',
}


class Wiki:
    """Page texts through the MediaWiki API, one slow request at a time, cached by revision."""

    def __init__(self):
        self.last = float('-inf')
        CACHE.mkdir(parents=True, exist_ok=True)

    def query(self, **params):
        time.sleep(max(0, self.last + random.uniform(*PAUSE) - time.monotonic()))
        params.update(action='query', format='json', formatversion=2)
        request = urllib.request.Request(API + '?' + urllib.parse.urlencode(params), headers=HEADERS)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            sys.exit(f'the wiki refused the request (HTTP {error.code}): wait some minutes and run this again, '
                     'the pages read so far are kept')
        except urllib.error.URLError as error:
            sys.exit(f'the wiki cannot be reached ({error.reason})')
        finally:
            self.last = time.monotonic()

    @staticmethod
    def file(title):
        return CACHE / (hashlib.sha256(title.encode()).hexdigest()[:24] + '.json')

    @staticmethod
    def fresh(file):
        return file.is_file() and time.time() - file.stat().st_mtime < FRESH

    def titles(self, prefix):
        file = self.file('titles ' + prefix)
        if self.fresh(file):
            return json.loads(file.read_text(encoding='utf-8'))
        found, more = [], {}
        while True:
            reply = self.query(list='allpages', apprefix=prefix, aplimit=500, **more)
            found += [page['title'] for page in reply['query']['allpages']]
            more = reply.get('continue')
            if not more:
                file.write_text(json.dumps(found, ensure_ascii=False), encoding='utf-8')
                return found

    def search(self, words):
        file = self.file('search ' + words)
        if not self.fresh(file):
            reply = self.query(list='search', srsearch=words, srlimit=100, srprop='')
            file.write_text(json.dumps([page['title'] for page in reply['query']['search']], ensure_ascii=False),
                            encoding='utf-8')
        return json.loads(file.read_text(encoding='utf-8'))

    def revisions(self, titles):
        latest = {}
        for start in range(0, len(titles), BATCH):
            reply = self.query(prop='revisions', rvprop='ids', titles='|'.join(titles[start:start + BATCH]))
            latest.update({page['title']: page['revisions'][0]['revid']
                           for page in reply['query']['pages'] if page.get('revisions')})
        return latest

    def pages(self, titles):
        """title -> {'revid', 'text'}, fetching only the pages that changed."""
        cached = {title: json.loads(self.file(title).read_text(encoding='utf-8'))
                  for title in titles if self.fresh(self.file(title))}
        latest = self.revisions([title for title in titles if title not in cached])
        for title in latest:
            file = self.file(title)
            if file.is_file():
                page = json.loads(file.read_text(encoding='utf-8'))
                if page['revid'] == latest[title]:
                    file.touch()
                    cached[title] = page
        stale = [title for title in latest if title not in cached]
        for start in range(0, len(stale), BATCH):
            more = {}
            while True:
                reply = self.query(prop='revisions', rvprop='ids|content', rvslots='main',
                                   titles='|'.join(stale[start:start + BATCH]), **more)
                for page in reply['query']['pages']:
                    for revision in page.get('revisions', []):
                        cached[page['title']] = {'title': page['title'], 'revid': revision['revid'],
                                                 'text': revision['slots']['main']['content']}
                        self.file(page['title']).write_text(
                            json.dumps(cached[page['title']], ensure_ascii=False), encoding='utf-8')
                more = reply.get('continue')
                if not more:
                    break
        return cached


def source(title, revid):
    return f'https://wiki.biligame.com/blhx/index.php?title={title}&oldid={revid}'


def norm(text):
    text = re.sub(r'\s+', '', unicodedata.normalize('NFKC', text)).lower()
    return text.translate(str.maketrans({'μ': 'u', 'µ': 'u', '倶': '俱', '“': '"', '”': '"', '‘': "'", '’': "'"}))


def real_names():
    """Resolves the {namecode:N} of the client texts."""
    codes = load('name_code')
    return lambda text: re.sub(r'\{namecode:(\d+)[^}]*\}', lambda m: codes[int(m[1])]['name'], text)


# --- build_times.json -------------------------------------------------------

# The wiki's names of ships whose client name is shared, by its disambiguation pages.
SHIP_ALIASES = {'新月': 201091, '约克': 203071, '约克DE': 403111, '莲SSSS': 10800031, '霞DOA': 10600031,
                '天城CV': 307151, '鳐CV': 307151}
BUILD_PAGE = '建造时间'


def build_times(wiki, write, keep):
    page = wiki.pages([BUILD_PAGE])[BUILD_PAGE]
    names, templates = {}, load('ship_data_template')
    for ship, row in load('ship_data_statistics').items():
        if ship % 10 == 1 and ship in templates and not 900000 <= ship < 901000:
            names.setdefault(norm(row['name']), set()).add(ship)
    text = re.sub(r'<!--.*?-->', '', page['text'], flags=re.S)
    marks = list(re.finditer(r'\{\{建造时间\s*\|\s*(\d+):(\d\d):(\d\d)', text))
    found = {}
    for n, mark in enumerate(marks):
        seconds = int(mark[1]) * 3600 + int(mark[2]) * 60 + int(mark[3])
        end = marks[n + 1].start() if n + 1 < len(marks) else len(text)
        for avatar in re.finditer(r'\{\{舰娘头像\|([^{}]+)\}\}', text[mark.end():end]):
            labels = [part.strip() for part in avatar[1].split('|') if part.strip() and '=' not in part]
            ids = set()
            for label in labels:
                ids |= {SHIP_ALIASES[label]} if label in SHIP_ALIASES else names.get(norm(label), set())
            if len(ids) != 1 or found.get(min(ids), seconds) != seconds:
                warn(f'build times: {"/".join(labels)} {mark[0][-8:]} not matched to one ship ({sorted(ids)})')
                continue
            found[ids.pop()] = seconds
    file = SERVER / 'build_times.json'
    known = {int(k): v for k, v in json.loads(file.read_text(encoding='utf-8')).items()}
    new = {k: v for k, v in found.items() if known.get(k) != v}
    ships = load('ship_data_statistics')
    for ship in sorted(new.keys() & known.keys()) if keep else ():
        warn(f'build times: {ship} {ships[ship]["name"]} is {known[ship]} here, {new.pop(ship)} on the wiki; kept')
    for ship, seconds in sorted(new.items()):
        print(f'  build times: {ship} {ships[ship]["name"]} {known.get(ship, "-")} -> {seconds}')
    print(f'build times: {len(found)} on the wiki, {len(new)} new or changed')
    if write and new:
        save(file, json.dumps({str(k): v for k, v in sorted({**known, **new}.items())}, indent=2) + '\n')


# --- drop_packs.json: the skin boxes whose odds an update notice publishes ---

NOTICE = re.compile(r'^20\d\d年\d+月\d+日.*港区改建$')
ODDS = '可获得角色换装及对应概率如下'


def skin_boxes(wiki, write, _keep):
    """Skin boxes hold a placeholder item, whose combination_display is the odds the client
    shows. For one without, their notice lists 'ship-「skin」 rate%'."""
    file = SERVER / 'drop_packs.json'
    packs = json.loads(file.read_text(encoding='utf-8'))
    named, virtual, items = real_names(), load('item_virtual_data_statistics'), load('item_data_statistics')
    shown = {str(number): row['combination_display'] for number, row in virtual.items()
             if row.get('combination_display') and row['name'].startswith('随机') and str(number) not in packs}
    skins_known, added = load('ship_skin_template'), {}
    for number, odds in shown.items():
        if sum(rate for _, rate in odds) != 10000 or any(skin not in skins_known for skin, _ in odds):
            warn(f'skin box {number}: its combination_display is not used, {odds}')
            continue
        added[number] = {'source': f'client item_virtual_data_statistics {number} combination_display', 'groups': [
            {'weight': rate // 10 if rate % 10 == 0 else rate / 10, 'pool': [[7, skin, 1]]} for skin, rate in odds]}
        print(f'  skin box {number}: {len(odds)} skins from the client')
    if write and added:
        add_packs(file, added)
    packs |= added
    boxes = {}
    for row in items.values():
        for entry in row.get('display_icon') or []:
            if (row.get('usage') == 'usage_drop' and entry[0] == 2 and entry[1] in virtual and entry[1] not in items
                    and virtual[entry[1]]['name'].startswith('随机') and '换装' in virtual[entry[1]]['name']
                    and str(entry[1]) not in packs):
                boxes[norm(row['name'])] = (entry[1], row['name'])
    if not boxes:
        return print('skin boxes: every box has its contents')
    ships, codes, skins = load('ship_data_statistics'), {}, {}
    for row in load('name_code').values():
        codes.setdefault(norm(row['code']), set()).add(norm(row['name']))
    for skin, row in load('ship_skin_template').items():
        ship = ships.get(row['ship_group'] * 10 + 1)
        form = row.get('change_skin')
        # of a skin with two forms the shop sells the first, the other comes with it
        if ship and not (isinstance(form, dict) and form.get('index', 1) > 1):
            skins.setdefault(norm(named(row['name'])), {})[skin] = norm(named(ship['name']))

    def skin_ids(ship, skin):
        """By its name, and by its ship when several have the name. A notice may give the
        ship's code name or the wiki's own (天城CV)."""
        owners = skins.get(norm(skin), {})
        if len(owners) == 1:
            return set(owners)
        if not owners:  # a slip in the notice: the one skin of that ship named nearly so
            owners = {skin_id: owner for name in difflib.get_close_matches(norm(skin), skins, cutoff=0.8)
                      for skin_id, owner in skins[name].items()}
        names = {norm(part) for part in ship.split('|')}
        names |= {name for part in names for name in codes.get(part, ())}
        return {skin_id for skin_id, owner in owners.items() if owner in names}

    notices = wiki.pages([title for title in wiki.search(ODDS) if NOTICE.match(title)])
    line = re.compile(r'^\s*[*※•]*\s*(.+?)\s*[-—–]\s*「(.+)」\s*(?:【[^】]*】)*\s*(\d+(?:\.\d+)?)\s*[%％]', re.M)
    added = {}
    for title, page in sorted(notices.items()):
        for head in re.finditer(r'※?\s*[<《「]([^<>《》\n]+?)[>》」]\s*可获得(?:的)?(?:角色)?换装及对应概率如下', page['text']):
            box = boxes.get(norm(re.sub(r'\s*复刻$', '', head[1])))
            if not box or str(box[0]) in added:
                continue
            block = re.split(r'\n\s*※', page['text'][head.end():])[0]
            block = re.sub(r'<br\s*/?>', '\n', block)
            block = re.sub(r'\{\{#info:.*?\]\]\}\}', '', block)
            block = re.sub(r'\{\{小图标\|([^{}]*)\}\}', r'\1', block).replace("'''", '')
            entries = line.findall(block)
            pool = [(skin_ids(ship, skin), ship, skin, float(rate)) for ship, skin, rate in entries]
            lost = [f'{ship}-{skin}' for ids, ship, skin, _ in pool if len(ids) != 1]
            total = sum(rate for *_, rate in pool)
            if lost or abs(total - 100) > 0.01:
                warn(f'skin box {box[1]} ({title}): not used, rates add up to {total}, not matched: {lost}')
                continue
            added[str(box[0])] = {'source': source(title, page['revid']), 'groups': [
                {'weight': round(rate * 10), 'pool': [[7, min(ids), 1]]} for ids, *_, rate in pool]}
            print(f'  skin box {box[1]}: {len(pool)} skins from {title}')
    print(f'skin boxes: {len(added)} of {len(boxes)} without contents found, no notice read has the odds of the rest')
    if write and added:
        add_packs(file, added)


def add_packs(file, added):
    """The file has a pack a line, in id order; the lines already there stay as they are."""
    lines = {}
    for line in file.read_text(encoding='utf-8').splitlines():
        key = re.match(r'\s*"(\d+)":', line)
        if key:
            lines[key[1]] = line.rstrip().rstrip(',')
    for key, pack in added.items():
        lines[key] = f'  "{key}": ' + json.dumps(pack, ensure_ascii=False, separators=(',', ':'))
    text = '{\n' + ',\n'.join(lines[k] for k in sorted(lines, key=int)) + '\n}\n'
    json.loads(text)
    save(file, text)


# --- the pages a person has to read -----------------------------------------

def watched(wiki, _write, _keep):
    reviewed = json.loads(REVIEWED.read_text(encoding='utf-8')) if REVIEWED.is_file() else {}
    for title, latest in wiki.revisions(list(WATCHED)).items():
        if reviewed.get(title) == latest:
            continue
        warn(f'{title} changed ({WATCHED[title]}): '
              f'https://wiki.biligame.com/blhx/index.php?title={title}&diff={latest}&oldid={reviewed.get(title, "prev")}')
    print(f'watched pages: compared with {REVIEWED.name}; set the revision there once the files are checked')


# --- commands ---------------------------------------------------------------

# The part that reads most is last, the wiki may refuse to go on.
PARTS = {'build': build_times, 'juus': None, 'watch': watched, 'boxes': skin_boxes}


def update(args):
    wiki = Wiki()
    for part in args.only or PARTS:
        if part != 'juus':
            PARTS[part](wiki, args.write, args.keep)
        elif args.lua:
            juus.update(wiki, args.write, args.lua, real_names(), norm, args.keep)
        else:
            print('juus posts: skipped, they need --lua')
    if not args.write:
        print('dry run: pass --write to update data/CN/server')


def add_commands(commands):
    one = commands.add_parser('wiki', help='refresh what BWIKI states outright')
    one.add_argument('--only', action='append', choices=PARTS, help='only this part (repeatable)')
    one.add_argument('--lua', type=Path, help='AzurLaneLuaScripts checkout, for the Juus posts')
    one.add_argument('--keep', action='store_true', help='only add: what the files have stays, whatever the wiki says now')
    one.add_argument('--write', action='store_true', help='write the files (default: show the changes)')
    one.set_defaults(run=update)
