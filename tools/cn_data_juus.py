"""juus_posts.txtpb and juus_option_replies.json of data/CN/server.

The client keeps the skeleton of every post: the keys of activity_ins_language
(ins_<post>, ins_discuss_<post>_<n>, ins_reply_<post>_<n>_<m>, ins_op_<post>_1_<option>,
op_reply_<post>_...) and, in the same order, the ids and characters of
activity_ins_npc_template. The texts of the posts the server pushes are blank there:
they come from BWIKI's transcripts, matched to the skeleton by who says what.
Comment times and picture names are those of the EN capture (data/EN/server), which
are the CN ones for every post known on both sides.
"""
from concurrent.futures import ThreadPoolExecutor
import datetime
import json
import re
import urllib.error
import urllib.request

from cn_data_lib import EN_SERVER, SERVER, load, lua_rows, lua_value, save, warn

CHANNEL = '啾啾热点频道'
ISSUES = 'JUUs动态'
PICTURES = 'https://line3-patch-blhx.bilibiligame.net/pic/'
ZONE = datetime.timezone(datetime.timedelta(hours=8))
EN_AHEAD = 15 * 3600  # both regions show the same wall clock time
CLIENT = 'client text'  # stands above the posts whose texts are the client's
ANYONE = 99999  # the character of comments without a ship
# Assumptions, only where neither the client nor the EN capture has a time:
FIRST_COMMENT, NEXT_COMMENT, NEXT_ANSWER = 120, 180, 20
# The posts and the comments of the news channel are numbered from here.
CHANNEL_POSTS, CHANNEL_IDS = 20000, 100000


def client(root):
    """Skeletons by post, and the characters of the comments."""
    root = root / 'CN' if (root / 'CN').is_dir() else root
    text = (root / 'sharecfg/activity_ins_language.lua').read_text(encoding='utf-8-sig')
    order = lua_value(text, re.search(r'activity_ins_language\.all = ', text).end())[0]
    words = {m[1]: lua_value(text, m.end())[0]['value'].replace('\\n', '\n')
             for m in re.finditer(r'(?m)^\s*(?:_G\.)?pg\.base\.activity_ins_language\.(\w+) = ', text)}
    comments = {int(k): v for k, v in lua_rows(root, 'activity_ins_npc_template').items()}
    posts = {}
    for key in order:
        match = re.fullmatch(r'(ins|ins_discuss|ins_reply|ins_op|op_reply)_(\d+)((?:_\d+)*)', key)
        if not match:
            continue
        post = posts.setdefault(int(match[2]), {'threads': {}, 'options': {}})
        path = [int(n) for n in match[3].split('_') if n]
        if match[1] == 'ins_discuss':
            post['threads'].setdefault(path[0], []).insert(0, key)
        elif match[1] == 'ins_reply':
            post['threads'].setdefault(path[0], []).append(key)
        elif match[1] == 'ins_op':
            post['options'].setdefault(path[1], [key])
        elif match[1] == 'op_reply':
            # <option>_<k> in the news channel, 1_<option> elsewhere: its options have one answer
            option = path[0] if int(match[2]) > CHANNEL_POSTS else path[1]
            post['options'].setdefault(option, [f'ins_op_{match[2]}_1_{option}']).append(key)
    return posts, words, comments


def number_comments(posts, comments):
    """key -> comment id. Rows still without a key follow the order of the skeletons,
    skipping an id before each option's answers."""
    ids = {row['message_persist']: k for k, row in comments.items() if row.get('message_persist')}
    free = {channel: iter(sorted(k for k, row in comments.items()
                                 if not row.get('message_persist') and (k > CHANNEL_IDS) == channel))
            for channel in (False, True)}
    for number in sorted(posts):
        post = posts[number]
        groups = [[key for thread in post['threads'].values() for key in thread]]
        groups += [option[1:] for _, option in sorted(post['options'].items())]
        missing = [key for group in groups for key in group if key not in ids]
        if not missing:
            continue
        for group in groups:
            taken = [next(free[number > CHANNEL_POSTS], None) for _ in group]
            if None in taken or (taken and taken[-1] - taken[0] != len(taken) - 1):
                raise ValueError(f'post {number}: the comment ids do not follow its texts')
            ids.update(zip(group, taken))
    return ids


# --- transcripts ------------------------------------------------------------

def templates(text):
    """The {{JUUS|..}} and {{JUUSNews|..}} calls of a page: the text before and the arguments."""
    end = 0
    for match in re.finditer(r'\{\{JUUS(?:News)?\|', text):
        depth, args, start, at = 1, [], match.end(), match.end()
        while at < len(text) and depth:
            if text.startswith(('{{', '[['), at):
                depth, at = depth + 1, at + 2
            elif text.startswith(('}}', ']]'), at):
                depth, at = depth - 1, at + 2
            elif text[at] == '|' and depth == 1:
                args.append(text[start:at])
                start = at = at + 1
            else:
                at += 1
        args.append(text[start:at - 2])
        yield text[end:match.start()], args
        end = at


def clean(text):
    text = re.sub(r'<br\s*/?>', '\n', text).replace('&nbsp;', ' ')
    text = re.sub(r'\{\{AF\|([^{}|]*)\}\}', r'\1', text)  # a ship's name with its picture
    text = re.sub(r'\[\[(?:[^\]|]*\|)?([^\]]*)\]\]', r'\1', text)
    text = re.sub(r"'''?|</?(?:small|big|b|i|center|span|font)\b[^>]*>", '', text)
    text = '\n'.join(line.strip() for line in text.splitlines())
    if re.search(r'\{\{|<\w', text):
        raise ValueError(f'markup left in {text[:60]!r}')
    return text.strip()


def transcripts(page):
    posts, thread = [], None
    for before, (kind, *args) in templates(page['text']):
        kind = kind.strip()
        if kind == '开始':
            named = dict(arg.split('=', 1) for arg in args if re.match(r'\s*(?:配图|日期)\s*=', arg))
            args = [arg for arg in args if not re.match(r'\s*(?:配图|日期)\s*=', arg)]
            posts.append({'head': clean(args[0]) if len(args) > 1 else '', 'text': clean(args[-1]),
                          'date': clean(named.get('日期', '')), 'threads': [], 'options': [], 'page': page})
        elif kind == '评论区开始' and len(args) >= 2:
            thread = [(clean(args[0]), clean('|'.join(args[1:])))]
            posts[-1]['threads'].append(thread)
        elif kind == '指挥官评论':
            # each option is a tab ("2="); the commander may speak again inside one
            if re.search(r'\d\s*=\s*$', before):
                thread = []
                posts[-1]['options'].append(thread)
            thread.append(('', clean('|'.join(args))))
        elif kind == '评论回复':
            thread.append((clean(args[0]), clean('|'.join(args[1:]))))
    return posts


def align(skeleton, said, who, norm):
    """Texts for the keys of threads (or options), pairing those with the same speakers.

    The transcripts name the ship behind a nickname and sometimes take it for another, so
    what is left is paired by most of its speakers, and at last line by line in order. The
    character of a comment is always the client's. None when the lines cannot be paired.
    """
    def agreement(keys, thread):
        named = [(name, line[0]) for name, line in zip(map(who, keys), thread) if name and line[0]]
        return sum(norm(a) == norm(b) for a, b in named) / len(named) if named else 1

    texts, keys_left, left = {}, list(skeleton), list(said)
    for enough in (1, 0.5):
        for keys in list(keys_left):
            same = [thread for thread in left if len(thread) == len(keys)]
            best = max(same, key=lambda thread: agreement(keys, thread), default=None)
            if best is not None and agreement(keys, best) >= enough:
                keys_left.remove(keys)
                left.remove(best)
                texts.update(zip(keys, (line[1] for line in best)))
    keys, lines = [key for group in keys_left for key in group], [line for thread in left for line in thread]
    if len(keys) == len(lines) and (len(keys) <= 1 or agreement(keys, lines) >= 0.5):
        texts.update(zip(keys, (line[1] for line in lines)))
        return texts, None
    if len(lines) < len(keys) and len(keys_left) == len(left) == 1 and agreement(keys, lines) == 1:
        # the transcript misses the end of a thread
        texts.update(zip(keys, (line[1] for line in lines)))
        return texts, None
    return None, [[who(key) for key in keys], [line[0] for line in lines]]


# --- the EN capture ---------------------------------------------------------

def capture():
    """post -> its time, pictures and comment times, as the EN server sent them."""
    posts, post = {}, None
    file = EN_SERVER / 'juus_posts.txtpb'
    if not file.is_file():
        warn(f'juus: no EN capture at {file}, new posts get assumed times and no picture')
        return {}
    text = file.read_text(encoding='utf-8')
    for block in text.split('ins_message_list:')[1:]:
        ids = re.findall(r'\bid:\s*(\d+)\s*time:\s*(\d+)', block)
        post = int(ids[0][0])
        names = {field: match[1] for field in ('picture', 'oalist_pic')
                 if (match := re.search(rf'\b{field}:\s*"[^"]*/([^"/]+)"', block))}
        posts[post] = {'times': {int(k): int(v) - EN_AHEAD for k, v in ids[1:] if int(k) != post}, **names}
    return posts


def on_cdn(names):
    """Those of the pictures the CN server has too."""
    def there(name):
        try:
            request = urllib.request.Request(PICTURES + name, method='HEAD', headers={'User-Agent': 'cn-data-check/1.0'})
            with urllib.request.urlopen(request, timeout=20) as response:
                return response.status == 200
        except urllib.error.URLError:
            return False
    with ThreadPoolExecutor(4) as pool:
        return {name for name, found in zip(names, pool.map(there, names)) if found}


# --- writing ----------------------------------------------------------------

def stamp(date):
    return int(datetime.datetime(*date[0], *date[1], tzinfo=ZONE).timestamp())


def quote(text):
    return json.dumps(text, ensure_ascii=False)


def entry(kind, comment, replies=()):
    lines = [f'  {kind}: {{', f'    id: {comment[0]}', f'    time: {comment[1]}', f'    text: {quote(comment[2])}']
    return lines + [f'    npc_reply: {reply}' for reply in replies] + ['  }']


def render(number, post):
    lines = [f'# {post["source"]}', 'ins_message_list: {', f'  id: {number}', f'  time: {post["time"]}',
             f'  text: {quote(post["text"])}', f'  picture: {quote(post["picture"])}']
    if post['options']:
        lines += ['  player_discuss: {', f'    id: {number}', '    time: 0']
        lines += [f'    text_list: {quote(text)}' for text in post['options']] + ['    text: ""', '  }']
    for thread in post['threads']:
        lines += entry('npc_discuss', thread[0], [reply[0] for reply in thread[1:]])
    for thread in post['threads']:
        for reply in thread[1:]:
            lines += entry('npc_reply', reply)
    lines += ['  good: 0', '  is_good: 0', '  is_read: 0']
    if post['oalist_pic']:
        lines.append(f'  oalist_pic: {quote(post["oalist_pic"])}')
    return '\n'.join(lines + ['}'])


HEADER = '''\
# Juus posts the CN client shows from what the server sends. Generated by
# scripts/cn_data.py wiki --only juus; see juus_posts.sources.md for what each part
# comes from. Like and read values start at zero as local state.
'''


def update(wiki, write, lua, named, norm, keep):
    posts, words, comments = client(lua)
    ids = number_comments(posts, comments)
    table, ships, en = load('activity_ins_template'), load('ship_data_statistics'), capture()
    file, answers_file = SERVER / 'juus_posts.txtpb', SERVER / 'juus_option_replies.json'
    old = {}
    for block in re.finditer(r'(?ms)^(?:# [^\n]*\n)?ins_message_list:\s*\{\s*id:\s*(\d+).*?^\}', file.read_text(encoding='utf-8')):
        old[int(block[1])] = block[0]
    old_answers = json.loads(answers_file.read_text(encoding='utf-8')) if answers_file.is_file() else {}
    # A post stays once it was served: commanders keep it after the client has its text.
    wanted = sorted({k for k, row in table.items() if row.get('is_active') == 1} | (old.keys() & table.keys()))
    blank = [k for k in wanted if not words.get(f'ins_{k}')]
    # Kept posts only change when the client gets the text of a transcribed one.
    kept = {k for k in old if keep and (k in blank or old[k].startswith(f'# {CLIENT}'))}
    spoken = []
    if set(blank) - kept:
        titles = [t for t in wiki.titles(CHANNEL) if '/' in t]
        issues = re.findall(r'标签\|(第[^|]+期)\|', wiki.pages([ISSUES])[ISSUES]['text'])[:3]
        titles += [f'{ISSUES}/{issue}' for issue in dict.fromkeys(issues)]
        for page in wiki.pages(titles).values():
            spoken += transcripts(page)

    def who(key):
        group = comments[ids[key]]['ship_group'] if key in ids else 0
        ship = ships.get(group * 10 + 1)
        return named(ship['name']) if ship and group != ANYONE else ''

    observed = EN_SERVER / 'juus_option_replies.json'
    observed = json.loads(observed.read_text(encoding='utf-8')) if observed.is_file() else {}
    pictures_there = on_cdn(sorted({known[field] for number in wanted for known in [en.get(number, {})]
                                    for field in ('picture', 'oalist_pic')
                                    if not (number in kept and f'\n  {field}: "https' in old[number])
                                    and known.get(field) and not table[number].get(f'{field}_persist')}))
    blocks, answers, counts = {}, {}, {'client': 0, 'wiki': 0, 'kept': 0, 'missing': 0}
    for number in wanted:
        row, skeleton = table[number], posts[number]
        threads = [thread for _, thread in sorted(skeleton['threads'].items())]
        options = [option for _, option in sorted(skeleton['options'].items())]
        texts, origin = {key: words.get(key, '') for group in threads + options for key in group}, CLIENT
        text = words.get(f'ins_{number}', '')
        # a picture once known stays, also when its server cannot be asked
        known, pictures = en.get(number, {}), {}
        for field, persisted in (('picture', 'picture_persist'), ('oalist_pic', 'oalist_pic_persist')):
            name, before = known.get(field), re.search(rf'(?m)^  {field}: "(.+)"$', old.get(number, ''))
            pictures[field] = (row.get(persisted) or (PICTURES + name if name in pictures_there else '')
                               or (before[1] if before else ''))
        if number in kept:
            counts['kept'] += 1
            blocks[number] = re.sub(r'(?m)^  picture: ""$', lambda _: f'  picture: {quote(pictures["picture"])}', old[number])
            if str(number) in old_answers:
                answers[str(number)] = old_answers[str(number)]
            continue
        if number in blank:
            title, failed, texts = norm(named(row.get('title') or '')), [], None
            for said in spoken:
                if title and title not in (norm(said['page']['title'].split('/', 1)[-1]), norm(said['head'])):
                    continue
                if not title and said['page']['title'].startswith(CHANNEL):
                    continue
                first, wrong = align(threads, said['threads'], who, norm)
                # the tabs follow the screen, which lists the options backwards
                second, wrong2 = align(options, said['options'][::-1], who, norm) if first is not None else (None, wrong)
                if second is not None:
                    texts, text = {**first, **second}, said['text']
                    origin = f'transcript: {said["page"]["title"]}, revision {said["page"]["revid"]}'
                    break
                failed.append((said['head'] or said['page']['title'], wrong2 or wrong))
            if texts is None:
                counts['missing'] += 1
                warn(f'juus {number} {row.get("title") or row.get("name")}: no transcript fits, kept as it was'
                      + (f' ({failed[:2]})' if title else ''))
                blocks[number] = old.get(number)
                if str(number) in old_answers:
                    answers[str(number)] = old_answers[str(number)]
                continue
            head, _, rest = text.partition('\n')
            if title and norm(head) == title:
                text = rest.strip()
        counts['wiki' if number in blank else 'client'] += 1
        time = stamp(row['time_persist'] or row['time'])
        said_at = {}
        for n, key in enumerate(key for thread in threads for key in thread):
            date = comments[ids[key]].get('time_persist')
            if ids[key] in known.get('times', {}):
                said_at[key] = known['times'][ids[key]]
                while said_at[key] < time:  # a post CN published some days after EN
                    said_at[key] += 24 * 3600
            elif date and date[1] != [0, 0, 0]:
                said_at[key] = stamp(date)
            else:
                said_at[key] = time + FIRST_COMMENT + n * NEXT_COMMENT
        if not pictures['picture']:
            print(f'  juus {number}: no known picture')
        blocks[number] = render(number, {
            'source': origin, 'time': time, 'text': text, **pictures,
            'options': [texts[option[0]] for option in options],
            'threads': [[(ids[key], said_at[key], texts[key]) for key in thread if texts.get(key)] for thread in threads]})
        for index, option in enumerate(options, 1):
            seen = {reply['id']: reply['delay'] for reply in observed.get(str(number), {}).get(str(index), [])}
            replies = [{'id': ids[key], 'delay': seen.get(ids[key], n * NEXT_ANSWER), 'text': texts[key]}
                       for n, key in enumerate(option[1:], 1) if texts.get(key)]
            if replies:
                answers.setdefault(str(number), {})[str(index)] = replies
    print(f'juus posts: {len(wanted)}: {counts["client"]} from the client, {counts["wiki"]} from transcripts, '
          f'{counts["kept"]} kept, {counts["missing"]} without a text')
    if not write:
        return
    save(file, HEADER + '\n' + '\n\n'.join(blocks[k] for k in wanted if blocks[k]) + '\n')
    lines = [f'  "{number}": {{\n' + ',\n'.join(
        f'    "{index}": [\n' + ',\n'.join('      ' + json.dumps(r, ensure_ascii=False) for r in replies) + '\n    ]'
        for index, replies in group.items()) + '\n  }' for number, group in answers.items()]
    save(answers_file, '{\n' + ',\n'.join(lines) + '\n}\n')
