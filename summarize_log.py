#!/usr/bin/env python3
"""Summarize the proxy's writes.jsonl as Markdown, ready to paste into a GitHub discussion.

    summarize_log.py [FILE] [--since 2026-12-20T00:00] [--until ...] [--tz Europe/Berlin] [--timeline]

FILE defaults to data/writes.jsonl. --since/--until take ISO times (interpreted in --tz, default UTC).
Without --timeline: one row per register with count, first/last time and the values seen.
With --timeline: additionally every write in order (useful around a grid charge or a mode change in the app).

writes.jsonl contains no client addresses; still check the output before posting it.
"""
import argparse
import json
import sys
from collections import Counter, OrderedDict
from datetime import datetime, timezone

try:
    from zoneinfo import ZoneInfo
except ImportError:                     # Python < 3.9
    ZoneInfo = None

MAX_VALUES = 8


def parse_time(text, tz):
    t = datetime.fromisoformat(text.replace('Z', '+00:00'))
    return t if t.tzinfo else t.replace(tzinfo=tz)


def load(lines, since=None, until=None, tz=timezone.utc):
    entries, broken = [], 0
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            e = json.loads(line)
            e['_t'] = parse_time(e['time'], timezone.utc)
        except (ValueError, KeyError, TypeError):
            broken += 1
            continue
        if since and e['_t'] < since or until and e['_t'] >= until:
            continue
        entries.append(e)
    entries.sort(key=lambda e: e['_t'])
    return entries, broken


def fmt_values(values):
    return '[' + ', '.join(str(v) for v in values) + ']'


def key_of(e):
    return e.get('register') or f"FC {e.get('fc')} (raw)"


def summarize(entries, tz=timezone.utc, timeline=False, broken=0):
    t = lambda e: e['_t'].astimezone(tz).strftime('%Y-%m-%d %H:%M:%S')
    zone = getattr(tz, 'key', None) or 'UTC'
    out = []
    if not entries:
        out.append('No writes in the selected period.')
        if broken:
            out.append(f'({broken} unreadable lines skipped)')
        return '\n'.join(out) + '\n'
    modes = Counter(e.get('mode', '?') for e in entries)
    out.append(f"**Writes:** {len(entries)} from {t(entries[0])} to {t(entries[-1])} ({zone}); "
               + ', '.join(f'{m}: {n}' for m, n in sorted(modes.items())))
    if broken:
        out.append(f'({broken} unreadable lines skipped)')
    out.append('')
    out.append('| Register | FC | Count | First | Last | Values (count) | Failed |')
    out.append('|---|---|---|---|---|---|---|')
    groups = OrderedDict()
    for e in sorted(entries, key=lambda e: (key_of(e), e['_t'])):
        groups.setdefault((key_of(e), e.get('fc')), []).append(e)
    for (reg, fc), es in groups.items():
        vals = Counter(fmt_values(e['values']) if 'values' in e else e.get('hex', '?') for e in es)
        shown = ', '.join(f'{v} ({n})' for v, n in vals.most_common(MAX_VALUES))
        if len(vals) > MAX_VALUES:
            shown += f', … {len(vals) - MAX_VALUES} more'
        failed = sum(1 for e in es if not e.get('ok', True))
        out.append(f'| {reg} | {fc} | {len(es)} | {t(es[0])} | {t(es[-1])} | {shown} | {failed} |')
    if timeline:
        out.append('')
        out.append(f'**Timeline ({zone})**')
        out.append('')
        out.append('```')
        for e in entries:
            v = fmt_values(e['values']) if 'values' in e else e.get('hex', '?')
            flag = '' if e.get('ok', True) else '  FAILED'
            out.append(f"{t(e)}  {e.get('mode', '?'):5}  FC{e.get('fc')}  {key_of(e)}  {v}{flag}")
        out.append('```')
    return '\n'.join(out) + '\n'


def main(argv=None):
    a = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    a.add_argument('file', nargs='?', default='data/writes.jsonl')
    a.add_argument('--since')
    a.add_argument('--until')
    a.add_argument('--tz', default='UTC', help='time zone for input and output, e.g. Europe/Berlin')
    a.add_argument('--timeline', action='store_true')
    args = a.parse_args(argv)
    if args.tz == 'UTC':
        tz = timezone.utc
    elif ZoneInfo is None:
        sys.exit('--tz needs Python 3.9 or newer')
    else:
        tz = ZoneInfo(args.tz)
    since = parse_time(args.since, tz) if args.since else None
    until = parse_time(args.until, tz) if args.until else None
    try:
        with open(args.file) as f:
            entries, broken = load(f, since, until, tz)
    except FileNotFoundError:
        entries, broken = [], 0
        print(f'{args.file} not found – no write recorded yet?', file=sys.stderr)
    sys.stdout.write(summarize(entries, tz, args.timeline, broken))


if __name__ == '__main__':
    main()
