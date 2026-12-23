#!/usr/bin/env python3
"""Refresh CN/server from BWIKI now and then, for the scheduled workflow.

These data change rarely, so the wiki is read 10 to 20 days apart, at random. A ship
or a post the new client tables brought and CN/server lacks moves that to 1 to 3 days,
once: a gap the wiki could not fill does not count again. So does a refusal of the wiki.
server_update.json keeps the time. Whatever goes wrong here is only a warning, the client tables are published anyway.
"""
import argparse
import datetime
import json
import os
from pathlib import Path
import random
import sys
import traceback

ROOT = Path(__file__).resolve().parents[1]
os.environ['CN_DATA'] = str(ROOT)
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cn_data_wiki as wiki  # noqa: E402
from cn_data_check import missing_ships, missing_posts  # noqa: E402
from cn_data_lib import warn  # noqa: E402

STATE = ROOT / 'server_update.json'
USUAL, SOON = (10, 20), (1, 3)  # days


def later(now, days):
    return now + datetime.timedelta(days=random.uniform(*days))


def gaps():
    return sorted({f'ship {ship}' for ship in missing_ships()} | {f'post {post}' for post in missing_posts()})


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--lua', type=Path, required=True, help='Lua repository checkout, for the Juus posts')
    parser.add_argument('--now', action='store_true', help='read the wiki whatever the time')
    parser.add_argument('--dry-run', action='store_true', help='only tell what would be done')
    args = parser.parse_args()
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    state = json.loads(STATE.read_text(encoding='utf-8')) if STATE.is_file() else {}
    due = datetime.datetime.fromisoformat(state['next']) if 'next' in state else later(now, USUAL)
    found = gaps()
    if set(found) - set(state.get('gaps', [])):
        print('new gaps:', ', '.join(found))
        due = min(due, later(now, SOON))
    if args.now or now >= due:
        print('reading the wiki')
        wiki.PAUSE, wait = (10, 30), USUAL
        for part in wiki.PARTS:
            try:
                wiki.update(argparse.Namespace(only=[part], write=not args.dry_run, keep=True, lua=args.lua))
            except SystemExit as refused:
                warn(f'server data: {refused}')
                wait = SOON
                break
            except Exception as error:  # a page laid out anew must not stop the release
                traceback.print_exc()
                warn(f'server data, {part}: {error!r}')
        due, found = later(now, wait), gaps()
    print('gaps left:', ', '.join(found) or 'none')
    print('next reading:', due.isoformat(timespec='seconds'))
    if not args.dry_run:
        STATE.write_text(json.dumps({'next': due.isoformat(timespec='seconds'), 'gaps': found}, indent=2) + '\n',
                         encoding='utf-8', newline='\n')


if __name__ == '__main__':
    main()
