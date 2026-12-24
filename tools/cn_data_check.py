"""What the client tables ask of data/CN/server and it does not have (offline)."""
import json
import re

from cn_data_lib import SERVER, load

POOLS = ('special', 'light', 'heavy')  # projectName of the permanent pools (buildPoolNames)
SHOWN = 12  # lines of a list, all of them with --all


def server(name):
    file = SERVER / name
    rows = json.loads(file.read_text(encoding='utf-8')) if file.is_file() else {}
    return {int(k): v for k, v in rows.items() if k.isdigit()} if isinstance(rows, dict) else rows


def report(what, found, everything=True):
    print(f'{what}: ' + (f'{len(found)} missing' if found else 'complete'))
    for line in found if everything else found[-SHOWN:]:
        print(f'  {line}')
    if not everything and len(found) > SHOWN:
        print(f'  ... and {len(found) - SHOWN} older ones (--all)')


def missing_ships():
    """Ships of the permanent pools and rate-up ships of the limited ones (type 1)
    without a construction time -> where they are drawn."""
    times, templates, wanted = server('build_times.json'), load('ship_data_template'), {}
    for group in load('ship_data_group').values():
        for line in group.get('description') or []:
            if len(line) > 1 and isinstance(line[1], list) and line[1][:1] == ['GETBOAT'] \
                    and line[1][1].get('projectName') in POOLS:
                wanted[group['group_type'] * 10 + 1] = 'permanent pool'
    for number, row in load('activity_template').items():
        if row.get('type') == 1 and isinstance(row.get('config_data'), list):
            wanted.update({entry[0]: f'activity {number}' for entry in row['config_data'] if isinstance(entry, list)})
    return {ship: where for ship, where in sorted(wanted.items()) if ship not in times and ship in templates}


def missing_posts():
    """Juus posts the client waits for and juus_posts.txtpb lacks -> their titles."""
    text = (SERVER / 'juus_posts.txtpb').read_text(encoding='utf-8')
    posts = {int(k) for k in re.findall(r'ins_message_list:\s*\{\s*id:\s*(\d+)', text)}
    return {k: row.get('title') or row.get('name') for k, row in load('activity_ins_template').items()
            if row.get('is_active') == 1 and k not in posts}


def check(args):
    ships, items, virtual, activities = (load(name) for name in (
        'ship_data_statistics', 'item_data_statistics', 'item_virtual_data_statistics', 'activity_template'))
    report('build times', [f'{ship} {ships[ship]["name"]} ({where})' for ship, where in missing_ships().items()])

    cats = {number for number, row in load('commander_data_template').items() if row.get('exp_cost', 1) and number < 50000}
    report('meowfficer training times', [f'{cat}' for cat in sorted(cats - server('meowfficer_times.json').keys())])

    # Boxes with a placeholder nobody gave contents to, and boxes without any.
    packs, lost = server('drop_packs.json'), []
    for number, row in sorted(items.items()):
        if row.get('usage') != 'usage_drop' or number in packs:
            continue
        icons = row.get('display_icon') or []
        holes = [e[1] for e in icons if e[0] == 2 and e[1] not in items and e[1] not in packs
                 and not (virtual.get(e[1]) or {}).get('display_icon')]
        if holes or not icons:
            lost.append(f'{number} {row["name"]}' + (f' (placeholders {holes})' if holes else ''))
    report('item boxes', lost, args.all)

    report('Juus posts', [f'{post} {title}' for post, title in missing_posts().items()])

    pictures = [f'{entry[1]} (activity {number})' for number, row in sorted(activities.items()) if row.get('type') == 43
                for entry in row.get('config_data') or [] if entry[1] not in server('coloring_awards.json')]
    report('coloring picture awards', pictures, args.all)

    # A shrine event (type 63) names the row whose reward it gives; the client only has its id.
    counts, gifts = load('activity_event_count'), server('event_count_awards.json')
    lost = [f'{counts[row["config_id"]]["reward"]} (activity {number})' for number, row in sorted(activities.items())
            if row.get('type') == 63 and row.get('time') != 'stop' and row.get('config_id') in counts
            and counts[row['config_id']]['reward'] not in gifts]
    report('event count awards', lost, args.all)
    stages = {entry[0] for row in load('expedition_daily_template').values() for entry in row.get('expedition_and_lv_limit_list') or []}
    daily = json.loads((SERVER / 'daily_awards.json').read_text(encoding='utf-8'))['stages']
    print(f'daily raids: {len(daily)} of {len(stages)} stages have their counts; the coins of all of them are unpublished')
