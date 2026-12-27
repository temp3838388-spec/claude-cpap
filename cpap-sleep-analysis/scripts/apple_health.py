"""Turn an Apple Health export into night files for the cpap-sleep-analysis skill.

On the iPhone: Health app > profile picture > Export All Health Data. This makes export.zip.

  python apple_health.py export.zip --out SLEEP_FOLDER [--start yyyy-mm-dd] [--end yyyy-mm-dd] [--source "Watch"]

Writes one JSON file per night (stages, breathing rate, heart rate, HRV, SpO2) and body_weight.json with weight, BMI and
body fat. The file is read in a stream, so exports of several GB work; this can take a few minutes.
"""
import argparse
import bisect
import datetime as dt
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cpaplib import parse_iso  # noqa: E402

PRE = 'HKQuantityTypeIdentifier'
SERIES = {PRE + 'RespiratoryRate': 'respiratory_rate', PRE + 'HeartRate': 'heart_rate', PRE + 'HeartRateVariabilitySDNN': 'hrv_sdnn_ms',
          PRE + 'OxygenSaturation': 'spo2_percent'}
BODY = {PRE + 'BodyMass': 'weight', PRE + 'BodyMassIndex': 'bmi', PRE + 'BodyFatPercentage': 'body_fat_pct'}
SLEEP = 'HKCategoryTypeIdentifierSleepAnalysis'
STAGE = {'AsleepCore': 'Core', 'AsleepDeep': 'Deep', 'AsleepREM': 'REM', 'Awake': 'Awake', 'AsleepUnspecified': 'Asleep', 'Asleep': 'Asleep'}


SHIFT = None                                     # --utc-offset; None = time zone of this computer


def when(text):
    """'2025-01-31 23:10:00 +0100' -> local wall-clock time.

    An export can write all dates with the zone offset of the day of the export, also those from the other half of the
    year. So the offset is applied, and the result is converted with the rules for that date.
    """
    return parse_iso(text, SHIFT)


def device(name):
    """Device type without the personal part, such as "Anna's Apple Watch"."""
    n = name.replace('\u00a0', ' ').replace('\u2019', "'")
    return next((d for k, d in (('watch', 'Apple Watch'), ('iphone', 'iPhone'), ('ipad', 'iPad')) if k in n.lower() and 'demo' not in n.lower()), re.sub(r"^.*?'s\s+", '', n).strip())


def records(path):
    if zipfile.is_zipfile(path):
        z = zipfile.ZipFile(path)
        names = [n for n in z.namelist() if n.lower().endswith('.xml') and not n.lower().endswith('export_cda.xml')]
        if not names:
            sys.exit('ERROR: the zip file has no export.xml')
        # The main file has another name in some languages; it is always the largest one.
        f = z.open(max(names, key=lambda n: z.getinfo(n).file_size))
    else:
        f = open(path, 'rb')
    with f:
        root = None
        try:
            for ev, el in ET.iterparse(f, events=('start', 'end')):
                if root is None:
                    root = el
                if ev == 'end' and el.tag == 'Record':
                    yield el.attrib
                    root.clear()
        except ET.ParseError as e:
            sys.exit(f'ERROR: the export file is damaged ({e}). Make a new export on the iPhone.')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('export', help='export.zip or export.xml')
    ap.add_argument('--out', required=True, help='folder for the night files')
    ap.add_argument('--start', help='first night (yyyy-mm-dd)')
    ap.add_argument('--end', help='last night (yyyy-mm-dd)')
    ap.add_argument('--source', help='use only sleep data from sources with this text in the name')
    ap.add_argument('--utc-offset', type=float, help='hours from UTC, if the nights were not in the time zone of this computer')
    a = ap.parse_args()
    global SHIFT
    SHIFT = a.utc_offset
    if not os.path.isfile(a.export):
        sys.exit(f'ERROR: file not found: {a.export}')
    try:
        lo = dt.date.fromisoformat(a.start) if a.start else dt.date.min
        hi = dt.date.fromisoformat(a.end) if a.end else dt.date.max
    except ValueError as e:
        sys.exit(f'ERROR: {e}. Use yyyy-mm-dd.')
    night = lambda t: (t - dt.timedelta(hours=12)).date()
    sleep, found = defaultdict(lambda: defaultdict(list)), defaultdict(list)
    series, body = defaultdict(list), defaultdict(list)
    bad = 0
    for r in records(a.export):
        k = r.get('type')
        try:
            if k == SLEEP:
                t0, t1 = when(r['startDate']), when(r['endDate'])
                s = STAGE.get(re.sub('^HKCategoryValueSleepAnalysis', '', r.get('value', '')))
                if s and t1 > t0 and (not a.source or a.source.lower() in r.get('sourceName', '').lower()):
                    found[r.get('sourceName', 'unknown')].append((t0, t1, s))
            elif k in SERIES:
                t, v = when(r['startDate']), float(r['value'])
                if lo <= t.date() + dt.timedelta(days=1) and t.date() <= hi + dt.timedelta(days=2) if hi < dt.date.max else lo <= t.date() + dt.timedelta(days=1):
                    series[SERIES[k]].append((t, round(v * 100 if k.endswith('OxygenSaturation') and v <= 1 else v, 2)))
            elif k in BODY:
                v = float(r['value'])
                body[BODY[k]].append({'date': when(r['startDate']).isoformat(), 'value': round(v * 100 if k.endswith('FatPercentage') and v <= 1 else v, 2),
                                      'unit': r.get('unit', ''), 'source': device(r.get('sourceName', ''))})
        except (KeyError, ValueError):
            bad += 1                             # a record without a date or value
    # A sleep belongs to the date on which it started, also if it goes past noon. A break of 3 hours starts a new sleep,
    # and so does a break of 1 hour if the noon rule gives another date after it.
    for name, st in found.items():
        end = d = None
        for x in sorted(st):
            if end is None or x[0] - end > dt.timedelta(hours=3) or (x[0] - end > dt.timedelta(hours=1) and night(x[0]) != d):
                d = night(x[0])
            end = max(end, x[1]) if end else x[1]
            if lo <= d <= hi:
                sleep[d][name].append(x)
    for v in series.values():
        v.sort()
    os.makedirs(a.out, exist_ok=True)
    used = Counter()
    for d in sorted(sleep):
        # Two devices or apps can write the same night. Mixing them would count time twice, so take the source with
        # real stages, then the one with the longest sleep.
        def quality(item):
            st = item[1]
            return (any(s in ('Core', 'Deep', 'REM') for _, _, s in st), sum((y - x).total_seconds() for x, y, s in st if s != 'Awake'))
        name, st = max(sleep[d].items(), key=quality)
        used[device(name)] += 1
        st = sorted(set(st))
        first, last = st[0][0] - dt.timedelta(hours=1), max(x[1] for x in st) + dt.timedelta(hours=1)
        total = Counter()
        for x, y, s in st:
            total[s] += (y - x).total_seconds() / 60
        j = {'schema': 'sleep-night/1', 'night': d.isoformat(), 'device': device(name),
             'summary_min': {k: round(v, 1) for k, v in total.items()},
             'stages': [[x.isoformat(), y.isoformat(), s] for x, y, s in st]}
        for k in SERIES.values():
            v = series.get(k, [])
            i0, i1 = bisect.bisect_left(v, (first,)), bisect.bisect_right(v, (last, 1e9))
            j[k] = [[t.isoformat(), x] for t, x in sorted(set(v[i0:i1]))]
        with open(os.path.join(a.out, f'sleep_{d}.json'), 'w', encoding='utf-8') as f:
            json.dump(j, f, indent=1)
    if body:
        with open(os.path.join(a.out, 'body_weight.json'), 'w', encoding='utf-8') as f:
            json.dump({k: sorted(v, key=lambda x: x['date']) for k, v in body.items()}, f, indent=1)
    print(f'{len(sleep)} nights written to {os.path.abspath(a.out)}')
    for k, v in used.most_common():
        print(f'  {v} nights from "{k}"')
    print('Body data: ' + (', '.join(f'{len(v)} {k}' for k, v in body.items()) or 'none'))
    if SHIFT is None and not dt.datetime.now().astimezone().utcoffset():
        print('NOTE: this computer uses UTC. If the user lives in another time zone, run this again with --utc-offset HOURS.')
    if bad:
        print(f'{bad} incomplete records skipped')
    if not sleep:
        print('No sleep data found. Was the watch worn at night, and is sleep tracking on?')


if __name__ == '__main__':
    main()
