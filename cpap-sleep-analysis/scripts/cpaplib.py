"""Core library for the cpap-sleep-analysis skill: file readers and shared calculations.

Needs Python 3.9+ and numpy. Everything is read-only except save_config().

Time model
  * A "night" is named by the calendar date on which it STARTED. A night runs noon to noon.
  * All results use REAL time. Real time = CPAP clock - clock_offset_min.
  * The analysis grid has one sample every 2 seconds. It runs from 10:00 on the night date to midnight of the next day
    (38 hours). So a sleep that goes past noon, or a corrected start just before noon, stays complete.
"""
import csv
import datetime as dt
import glob
import gzip
import json
import os
import re
from collections import Counter

import numpy as np

GRID_S = 2                      # seconds per grid sample
GRID_START_H = 10               # hour of the night date at which the grid starts
GRID_SEC = 38 * 3600            # length of the grid
GRID_N = GRID_SEC // GRID_S
APNEA_CODES = ('OA', 'CA', 'UA')
AHI_CODES = ('OA', 'CA', 'UA', 'H')
EVENT_NAMES = {'OA': 'obstructive apnea', 'CA': 'central (clear-airway) apnea', 'UA': 'unclassified apnea',
               'H': 'hypopnea', 'RERA': 'RERA / arousal'}
DEFAULT_CONFIG = {
    'archive': None,            # folder that holds DATALOG and STR.edf (a copy of the card)
    'sleep_dir': None,          # folder with night JSON files from a watch or ring
    'clock_offset_min': None,   # CPAP clock minus real time, in minutes; null = not measured yet
    'clock_offset_date': None,  # a date on which this offset was correct
    'skip_min': 30,             # minutes ignored after each mask-on (reading, adjusting the mask, falling asleep)
    'large_leak_lpm': 24,       # L/min
    'strap_axes': {'lateral': 'Y', 'left_sign': 1, 'front': 'Z', 'back_sign': 1, 'vertical': 'X', 'calibrated': False},
    'notes': {},                # free text from the setup interview: machine, devices, goals
}


class CpapError(Exception):
    """A problem that the user can fix; shown without a traceback."""


# ------------------------------------------------------------------ configuration
def load_config(path):
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if path and os.path.exists(path):
        try:
            with open(path, encoding='utf-8-sig') as f:
                user = json.load(f)
        except json.JSONDecodeError as e:
            raise CpapError(f'{path} is not valid JSON: {e}')
        if not isinstance(user, dict):
            raise CpapError(f'{path} must contain a JSON object: {{...}}')
        axes = dict(cfg['strap_axes'], **(user.get('strap_axes') or {}))
        cfg.update({k: v for k, v in user.items() if v is not None})
        cfg['strap_axes'] = axes
        for k in ('archive', 'sleep_dir'):
            if cfg[k] is not None and not isinstance(cfg[k], str):
                raise CpapError(f'{path}: "{k}" must be a folder path in quotes')
        for k in ('skip_min', 'large_leak_lpm', 'clock_offset_min'):
            if cfg[k] is not None:
                try:
                    cfg[k] = float(cfg[k])
                except (TypeError, ValueError):
                    raise CpapError(f'{path}: "{k}" must be a number')
        if not isinstance(cfg['notes'], dict):
            raise CpapError(f'{path}: "notes" must be an object')
    return cfg


def show_path(p):
    """Path for messages. Long numbers can be a machine serial number, so they are masked."""
    return re.sub(r'\d{7,}(?=\d{3})', '...', str(p))


def utc_shift(day):
    """Offset of the computer's time zone from UTC at noon of a date."""
    return dt.datetime.combine(day, dt.time(12)).astimezone().utcoffset()


def save_config(path, cfg):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, indent=2)
        f.write('\n')


# ------------------------------------------------------------------ EDF files
def read_edf(path):
    """Read one EDF/EDF+ file. Returns start, recdur (s per record), nrec, sigs and ann.

    ResMed leaves the record count at -1 when a session ends without a clean stop (power cut), so the count is
    then calculated from the file size. A file without any complete record raises CpapError.
    """
    try:
        with (gzip.open if path.lower().endswith('.gz') else open)(path, 'rb') as f:
            raw = f.read()
    except (EOFError, gzip.BadGzipFile):
        raise CpapError(f'{os.path.basename(path)}: damaged compressed file')
    if len(raw) < 256:
        raise CpapError(f'{os.path.basename(path)}: empty or damaged file')
    h = raw[:256].decode('latin-1')
    try:
        ns = int(h[252:256])
        nrec = int(h[236:244])
        recdur = float(h[244:252])
        hdr = int(h[184:192])
        start = dt.datetime.strptime(h[168:176] + ' ' + h[176:184], '%d.%m.%y %H.%M.%S')
    except ValueError as e:
        raise CpapError(f'{os.path.basename(path)}: not a readable EDF header ({e})')
    pos = 256

    def field(width):
        nonlocal pos
        vals = [raw[pos + i * width: pos + (i + 1) * width].decode('latin-1').strip() for i in range(ns)]
        pos += width * ns
        return vals

    try:
        labels = field(16); field(80); dims = field(8)
        pmin = [float(x) for x in field(8)]; pmax = [float(x) for x in field(8)]
        dmin = [float(x) for x in field(8)]; dmax = [float(x) for x in field(8)]
        field(80); spr = [int(x) for x in field(8)]
    except ValueError as e:
        raise CpapError(f'{os.path.basename(path)}: damaged signal header ({e})')
    width = sum(spr)
    if width == 0:
        raise CpapError(f'{os.path.basename(path)}: no signals')
    on_disk = max(0, (len(raw) - hdr) // (2 * width))
    cut = nrec > on_disk                         # the header promises more than the file holds: an incomplete copy
    nrec = on_disk if nrec < 0 else min(nrec, on_disk)
    if nrec == 0:
        raise CpapError(f'{os.path.basename(path)}: no data records (session cut off at the start)')
    data = np.frombuffer(raw, dtype='<i2', count=nrec * width, offset=hdr).reshape(nrec, width)
    sigs, ann, off = {}, [], 0
    for i, lab in enumerate(labels):
        block = data[:, off:off + spr[i]]
        off += spr[i]
        if lab.startswith('EDF Annotations'):
            for r in range(nrec):
                for tal in block[r].tobytes().decode('utf-8', 'replace').split('\x00'):
                    parts = tal.split('\x14')
                    head = parts[0].split('\x15')
                    try:
                        onset = float(head[0])
                        dur = float(head[1]) if len(head) > 1 and head[1] else 0.0
                    except ValueError:
                        continue
                    ann += [(onset, dur, t.strip()) for t in parts[1:] if t.strip()]
            continue
        scale = (pmax[i] - pmin[i]) / (dmax[i] - dmin[i]) if dmax[i] != dmin[i] else 1.0
        sigs[lab] = {'v': (block.astype(float) - dmin[i]) * scale + pmin[i], 'dim': dims[i]}
    return {'start': start, 'recdur': recdur, 'nrec': nrec, 'sigs': sigs, 'ann': ann, 'cut': cut}


# Signal names differ between machine generations; the first matching pattern wins.
SIGNALS = {
    'flow': (r'^Flow\.\d+ms$', r'^Flow$'),
    'ipap': (r'^Press\.\d+s$', r'^Insp Pres', r'^Therapy Pres'),
    'epap': (r'^EprPress\.', r'^Exp Pres'),
    'mask': (r'^MaskPress\.', r'^Mask Pres'),
    'leak': (r'^Leak',),
    'rr': (r'^RespRate', r'^RR$'),
    'mv': (r'^MinVent', r'^MV$'),
    'fl': (r'^FlowLim', r'^FFL'),
    'snore': (r'^Snore',),
    'spo2': (r'^SpO2',),
    'pulse': (r'^Pulse',),
}


def signal(edf, kind):
    """Return (values, seconds per sample) for a signal kind, or (None, None). Per-second units become per-minute."""
    for pat in SIGNALS[kind]:
        for lab, s in edf['sigs'].items():
            if re.match(pat, lab, re.I):
                v = s['v'].ravel()
                if s['dim'].strip().lower().endswith('/s'):
                    v = v * 60
                return v, edf['recdur'] / s['v'].shape[1]
    return None, None


def event_code(text):
    """Map event text from ResMed files or an OSCAR export to a short code, or None if it is not a breathing event."""
    t = re.sub(r'[\s_\-]+', '', text).lower()
    if t.startswith('recording'):
        return None
    if 'hypopnea' in t or 'hypopnoea' in t or t == 'h':
        return 'H'
    if 'clearairway' in t or 'central' in t or t == 'ca':
        return 'CA'
    if 'obstructive' in t or t == 'oa':
        return 'OA'
    if 'rera' in t or 'arousal' in t or t == 're':
        return 'RERA'
    if t in ('apnea', 'apnoea', 'ua', 'a', 'unclassifiedapnea'):
        return 'UA'
    return None


# ------------------------------------------------------------------ finding data
OTHER_BRANDS = (('P-Series', 'Philips Respironics'), ('FPHCARE', 'Fisher & Paykel'), ('config.pscfg', 'Loewenstein prisma'),
                ('therapy.psdat', 'Loewenstein prisma'), ('WM_DATA.TDF', 'Weinmann / Loewenstein'), ('DV5', 'DeVilbiss / Drive'))


def find_root(path):
    """Return the folder that holds DATALOG (the path itself, or a folder up to two levels below it)."""
    if not path:
        raise CpapError('No data folder is set. Run "init --archive FOLDER" first, or pass --archive.')
    path = os.path.expanduser(path)
    if not os.path.isdir(path):
        raise CpapError(f'Folder not found: {show_path(path)}')
    if os.path.basename(os.path.normpath(path)).upper() == 'DATALOG':
        return os.path.dirname(os.path.normpath(path))
    for pat in ('', '*', os.path.join('*', '*')):
        for d in sorted(glob.glob(os.path.join(glob.escape(path), pat)) if pat else [path]):
            if os.path.isdir(os.path.join(d, 'DATALOG')):
                return d
    names = os.listdir(path)
    for mark, brand in OTHER_BRANDS:
        if any(n.lower() == mark.lower() for n in names):
            raise CpapError(f'This looks like a {brand} card. The direct reader supports ResMed only. '
                            'Use OSCAR and its CSV export (see references/machines.md).')
    raise CpapError(f'No ResMed data (DATALOG folder) in {show_path(path)}. Items found: {", ".join(names[:12]) or "none"}')


def machine_info(root):
    """Product name from the Identification file. The serial number is masked on purpose."""
    info = {'product': 'unknown', 'serial': ''}
    for f in glob.glob(os.path.join(glob.escape(root), 'Identification.*')):
        if f.lower().endswith('.crc'):
            continue
        with open(f, encoding='utf-8', errors='replace') as fh:
            t = fh.read()
        m = re.search(r'#PNA\s+(\S+)', t) or re.search(r'"ProductName"\s*:\s*"([^"]+)"', t)
        if m:
            info['product'] = m.group(1).replace('_', ' ')
        m = re.search(r'#SRN\s+(\S+)', t) or re.search(r'"SerialNumber"\s*:\s*"([^"]+)"', t)
        if m:
            info['serial'] = '...' + m.group(1)[-3:]
    return info


def night_of(t):
    """Night name (yyyymmdd) of a machine-clock time: the noon-to-noon rule."""
    return (t - dt.timedelta(hours=12)).strftime('%Y%m%d')


FILE_NAME = re.compile(r'(\d{8}_\d{6})_(\w+)\.edf(\.gz)?$', re.I)


def list_nights(root):
    """All nights with data. Layouts: one folder per night (cards), all files together (old cards), or one folder per
    year with the files in it (backups made by OSCAR). Returns (nights, flat)."""
    nights, flat = set(), False
    todo = [os.path.join(root, 'DATALOG')]
    while todo:
        d = todo.pop()
        for e in os.scandir(d):
            m = FILE_NAME.match(e.name)
            if m:
                flat = True
                nights.add(night_of(dt.datetime.strptime(m.group(1), '%Y%m%d_%H%M%S')))
            elif re.fullmatch(r'\d{8}', e.name) and e.is_dir():
                nights.add(e.name)
            elif re.fullmatch(r'\d{4}', e.name) and e.is_dir():
                todo.append(e.path)
    return sorted(nights), flat


def night_files(root, night, kind):
    log = os.path.join(glob.escape(root), 'DATALOG')
    out = {}
    for d in (night, os.path.join(night[:4], night)):
        for f in glob.glob(os.path.join(log, d, f'*_{kind}.edf*')):
            out[os.path.basename(f).lower().replace('.gz', '')] = f
    if not out:
        day = dt.datetime.strptime(night, '%Y%m%d')
        for d in {'', night[:4], f'{day + dt.timedelta(days=1):%Y}'}:
            for x in (day, day + dt.timedelta(days=1)):
                for f in glob.glob(os.path.join(log, d, f'{x:%Y%m%d}_*_{kind}.edf*')):
                    m = FILE_NAME.match(os.path.basename(f))
                    if m and night_of(dt.datetime.strptime(m.group(1), '%Y%m%d_%H%M%S')) == night:
                        out[os.path.basename(f).lower().replace('.gz', '')] = f
    return [out[k] for k in sorted(out) if FILE_NAME.match(os.path.basename(out[k]))]


def parse_night(text, root=None):
    """Accept yyyymmdd, yyyy-mm-dd or 'last'."""
    if not text or text == 'last':
        for n in reversed(list_nights(root)[0]):
            if night_files(root, n, 'PLD'):
                return n
        raise CpapError('No night with detailed data was found.')
    n = text.replace('-', '')
    if not re.fullmatch(r'\d{8}', n):
        raise CpapError(f'Night "{text}" is not a date. Use yyyy-mm-dd (the date on which the night started).')
    try:
        dt.datetime.strptime(n, '%Y%m%d')
    except ValueError:
        raise CpapError(f'Night "{text}" does not exist in the calendar.')
    return n


# ------------------------------------------------------------------ one night
class Night:
    """Sessions, events and 2-second signals of one night, in real time on the noon-to-noon grid."""

    def __init__(self, root, night, offset_min=0.0, skip_min=30, need_flow=False):
        self.night = night
        self.base = dt.datetime.strptime(night, '%Y%m%d') + dt.timedelta(hours=GRID_START_H)
        self.off = dt.timedelta(minutes=offset_min or 0.0)
        self.damaged, self.cut, self.lonely = [], [], []
        self.events_known = False
        self.sig = {k: np.full(GRID_N, np.nan) for k in ('ipap', 'epap', 'leak', 'rr', 'mv', 'fl', 'snore')}
        self.on = np.zeros(GRID_N, bool)
        self.keep = np.zeros(GRID_N, bool)
        self.sessions = []
        for f in night_files(root, night, 'PLD'):
            p = self._read(f)
            if p is None:
                continue
            s0 = self.sec(p['start'] - self.off)
            length = p['nrec'] * p['recdur']
            i0, i1 = self._clip(s0), self._clip(s0 + length)
            if i1 <= i0:
                continue
            for k in self.sig:
                v, step = signal(p, k)
                if v is None:
                    continue
                idx = ((np.arange(i0, i1) + 0.5) * GRID_S - s0) / step
                self.sig[k][i0:i1] = v[np.clip(idx.astype(int), 0, len(v) - 1)]
            if p['cut']:
                self.cut.append(os.path.basename(f))
            self.on[i0:i1] = True
            self.sessions.append((s0, s0 + length))
        if not self.sessions:
            raise CpapError(f'No detailed CPAP data for night {night}. Is the date the day on which the night started?')
        self.sessions.sort()
        self.keep_from, last_end, keep = [], None, None
        for s0, s1 in self.sessions:            # a restart within 10 minutes continues the same settling-in window
            if last_end is None or s0 - last_end >= 600:
                keep = s0 + skip_min * 60
            self.keep_from.append(max(s0, keep))
            self.keep[self._clip(max(s0, keep)):max(self._clip(max(s0, keep)), self._clip(s1))] = True
            last_end = s1
        self.events = self._events(root)
        self.flow, self.flow_fs = None, 25
        if need_flow:
            self._load_flow(root)

    def _read(self, f):
        try:
            return read_edf(f)
        except CpapError as e:
            self.damaged.append(str(e))
            return None

    def sec(self, t):
        return (t - self.base).total_seconds()

    def clock(self, s, fmt='%H:%M:%S'):
        return (self.base + dt.timedelta(seconds=float(s))).strftime(fmt)

    @staticmethod
    def _clip(s):
        return int(min(max(s // GRID_S, 0), GRID_N))

    def at(self, s):
        return int(min(max(s // GRID_S, 0), GRID_N - 1))

    def _events(self, root):
        """Breathing events as (end second, duration, code). ResMed writes the time at which the event ENDED."""
        ev, starts, broken = set(), [], []
        for f in night_files(root, self.night, 'EVE'):
            e = self._read(f)
            if e is None:
                broken.append((self.sec(dt.datetime.strptime(FILE_NAME.match(os.path.basename(f)).group(1), '%Y%m%d_%H%M%S') - self.off), os.path.basename(f)))
                continue
            self.events_known = True
            starts.append(self.sec(e['start'] - self.off))
            if e['cut']:
                self.cut.append(os.path.basename(f))
            for onset, dur, text in e['ann']:
                code = event_code(text)
                s = round(self.sec(e['start'] - self.off) + onset, 1)
                if code and 0 <= s < GRID_SEC:
                    ev.add((s, dur, code))
        # Most sessions have their own event file, but the machine sometimes leaves it out. So this is only a hint.
        self.lonely = [s0 for s0, s1 in self.sessions if s1 - s0 > 1800 and not any(-5 <= s0 - x <= 120 for x in starts)]
        # A damaged event file is harmless if it belongs to a session that was cut off at once.
        self.cut += [name for s, name in broken if any(-5 <= s0 - s <= 120 for s0 in self.lonely)]
        return sorted(ev)

    def _load_flow(self, root):
        fs = self.flow_fs
        self.flow = np.full(GRID_SEC * fs, np.nan)
        for f in night_files(root, self.night, 'BRP'):
            p = self._read(f)
            if p is None:
                continue
            v, step = signal(p, 'flow')
            if v is None:
                continue
            s0 = self.sec(p['start'] - self.off)
            i0 = max(0, int(round(s0 * fs)))
            i1 = min(len(self.flow), int(round((s0 + len(v) * step) * fs)))
            if i1 > i0:
                idx = ((np.arange(i0, i1) / fs - s0) / step).round().astype(int)
                self.flow[i0:i1] = v[np.clip(idx, 0, len(v) - 1)]

    def kept_events(self, mask=None, lead=0):
        """Events that START inside the mask. `lead` looks some seconds earlier, for example at the position before a turn."""
        m = self.keep if mask is None else mask
        return [e for e in self.events if m[self.at(e[0] - max(e[1], 1) - lead)]]

    def breathing_jumps(self):
        """Sudden large breaths: an indirect sign of a short awakening. Returns start seconds, one per minute at most."""
        rr, mv, k = self.sig['rr'], self.sig['mv'], self.keep
        if not k.any() or np.isnan(rr[k]).all() or np.isnan(mv[k]).all():
            return []
        with np.errstate(invalid='ignore'):
            j = np.where(k & ((rr >= np.nanmedian(rr[k]) + 8) | (mv >= 1.8 * np.nanmedian(mv[k]))))[0]
        out, last = [], None
        for i in j:
            if last is None or (i - last) * GRID_S > 60:
                out.append(i * GRID_S)
            last = i
        return out


def rates(events, hours):
    c = Counter(e[2] for e in events)
    r = {k: (c[k], c[k] / hours if hours > 0 else float('nan')) for k in ('OA', 'CA', 'H', 'UA', 'RERA')}
    n = sum(c[k] for k in AHI_CODES)
    r['AHI'] = (n, n / hours if hours > 0 else float('nan'))
    return r


def rate_text(r):
    return '  '.join(f'{k} {r[k][0]} ({r[k][1]:.2f}/h)' for k in ('OA', 'CA', 'H', 'UA') if k != 'UA' or r['UA'][0]) + \
        f'  | total {r["AHI"][0]} ({r["AHI"][1]:.2f}/h)'


# ------------------------------------------------------------------ STR.edf daily summaries
MODES_11 = {1: 1, 2: 11, 3: 0}                   # the Series 11 machines number the first modes differently
MODES = {0: 'CPAP (fixed)', 1: 'AutoSet (automatic CPAP)', 3: 'Bilevel S (fixed)', 4: 'Bilevel ST', 5: 'Bilevel T',
         6: 'VAuto (automatic bilevel)', 7: 'ASV', 8: 'ASVAuto', 9: 'iVAPS', 11: 'AutoSet for Her'}
PRESSURE_SETTING = re.compile(r'(^S\..*(Press|IPAP|EPAP|\.PS|MinPS|MaxPS|EPR\.(Level|EPREnable)))|'
                              r'^(Set Pressure|IPAP|EPAP|Max IPAP|Min EPAP|PS|Max Press\w*|Min Press\w*|EPR|EPR Level)$', re.I)


def read_str(root):
    """Merge STR.edf with older copies in STR_Backup. Returns {date: row}; the machine keeps only about a year itself."""
    g = glob.escape(root)
    files = sorted(glob.glob(os.path.join(g, 'STR_Backup', '*.edf*'))) + sorted(glob.glob(os.path.join(g, 'STR.edf*')), reverse=True)
    series11 = bool(re.search(r'\b11\b', machine_info(root)['product']))
    if not files:
        raise CpapError(f'No STR.edf in {show_path(root)}. Copy the whole card, not only DATALOG.')
    days, problems = {}, []
    for f in files:                               # STR.edf is last, so the newest values win
        try:
            p = read_edf(f)
        except CpapError as e:
            problems.append(str(e))
            continue
        first = {k: s['v'][:, 0] for k, s in p['sigs'].items()}
        dur = next((first[k] for k in ('Duration', 'Mask Dur') if k in first), None)
        if dur is None or 'AHI' not in first:
            problems.append(f'{os.path.basename(f)}: no usage or AHI signal')
            continue
        for r in range(p['nrec']):
            if dur[r] <= 0 or first['AHI'][r] < 0:
                continue
            d = p['start'].date() + dt.timedelta(days=r)
            row = {'hours': dur[r] / 60}
            for k in ('AHI', 'OAI', 'CAI', 'HI', 'UAI'):
                row[k] = max(0.0, float(first[k][r])) if k in first else float('nan')
            for name, keys in (('leak95', ('Leak.95', 'Leak 95')), ('leak50', ('Leak.50', 'Leak Med'))):
                row[name] = next((float(first[k][r]) * 60 for k in keys if k in first), float('nan'))
            row['mode'] = int(round(first['Mode'][r])) if 'Mode' in first else None
            if series11 and row['mode'] is not None:
                row['mode'] = MODES_11.get(row['mode'], 100 + row['mode'])      # 100+ = not decoded
            row['settings'] = {k: round(float(v[r]), 1) for k, v in first.items() if PRESSURE_SETTING.search(k) and v[r] > -0.05}
            if d not in days or f == files[-1] or row['hours'] >= days[d]['hours']:
                days[d] = row
    if not days:
        raise CpapError('STR.edf has no days with use. ' + ' '.join(problems))
    return days


def active_settings(row):
    """Keep only the settings that belong to the active mode, with short names."""
    s, m = row['settings'], row['mode']
    group = {0: ('S.C.Press', 'Set Pressure'), 1: ('S.AS.', 'S.A.', 'Max Press', 'Min Press'), 11: ('S.AFH.', 'S.AS.', 'S.A.'),
             3: ('S.BL.', 'IPAP', 'EPAP'), 6: ('S.VA.', 'Max IPAP', 'Min EPAP', 'PS')}.get(m)
    epr = m in (0, 1, 11)
    out = {}
    for k, v in s.items():
        if re.search(r'StartPress', k):
            continue
        if (group is None and 'EPR' not in k) or (group and any(k == g or (g.endswith('.') and k.startswith(g)) or
                                                                (g.endswith('Press') and k.startswith(g)) for g in group)) or (epr and 'EPR' in k):
            out[re.sub(r'^S\.(\w+)\.', lambda q: 'EPR ' if q.group(1) == 'EPR' else '', k)] = v
    return out or {k: v for k, v in s.items() if v}


def settings_text(row):
    m = row['mode']
    mode = MODES.get(m, f'mode number {m % 100} (not decoded, look at the screen)' if m is not None else 'mode unknown')
    return mode + ': ' + ', '.join(f'{k} {v:g}' for k, v in active_settings(row).items())


def str_days(path):
    """Days with use in one summary file (empty if the file is damaged)."""
    try:
        p = read_edf(path)
    except CpapError:
        return set()
    v = next((p['sigs'][k]['v'][:, 0] for k in ('Duration', 'Mask Dur') if k in p['sigs']), [])
    return {p['start'].date() + dt.timedelta(days=i) for i, x in enumerate(v) if x > 0}


def permutation_p(a, b, n=10000):
    """How often randomly mixed groups of nights differ at least this much in the mean. One value per night."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    if len(a) < 3 or len(b) < 3:
        return float('nan')
    z, d, rng = np.r_[a, b], abs(a.mean() - b.mean()), np.random.default_rng(0)
    hits = 0
    for _ in range(n):
        q = rng.permutation(z)
        hits += abs(q[:len(a)].mean() - q[len(a):].mean()) >= d - 1e-12
    return (hits + 1) / (n + 1)


# ------------------------------------------------------------------ watch or ring data
STAGES = {'awake': 'Awake', 'wake': 'Awake', 'core': 'Core', 'light': 'Core', 'n1': 'Core', 'n2': 'Core', 'deep': 'Deep', 'n3': 'Deep',
          'sws': 'Deep', 'rem': 'REM', 'asleep': 'Asleep', 'unspecified': 'Asleep', 'asleepunspecified': 'Asleep'}
ASLEEP = ('Core', 'Deep', 'REM', 'Asleep')


def parse_iso(text, utc_offset_h=None):
    """ISO date and time -> naive local time. A stated zone (Z, -05:00, -0500) is converted, never dropped."""
    x = text.strip().replace(' ', 'T', 1).replace(' ', '')
    m = re.fullmatch(r'(\d{4}-\d{2}-\d{2})T(\d{1,2}:\d{2}(?::\d{2})?)(?:[.,]\d+)?(Z|z|[+-]\d{2}:?\d{2})?', x)
    if not m:
        raise ValueError(f'"{text}" is not a date and time such as 2025-01-31T23:10:00')
    hms = m.group(2) if len(m.group(2)) > 5 else m.group(2) + ':00'
    t = dt.datetime.fromisoformat(f'{m.group(1)}T{hms.zfill(8)}')
    z = m.group(3)
    if not z:
        return t
    mins = 0 if z in 'Zz' else (1 if z[0] == '+' else -1) * (int(z[1:3]) * 60 + int(z[-2:]))
    utc = t.replace(tzinfo=dt.timezone.utc) - dt.timedelta(minutes=mins)
    if utc_offset_h is not None:
        return utc.replace(tzinfo=None) + dt.timedelta(hours=utc_offset_h)
    return utc.astimezone().replace(tzinfo=None)


def parse_clock(text):
    """9:30, 09:30:15 or 10:46 PM -> time."""
    m = re.fullmatch(r'(\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?\s*([AaPp])?\.?[Mm]?\.?', text.strip().replace('\u202f', ' '))
    if not m:
        raise ValueError(f'"{text}" is not a clock time')
    h = int(m.group(1))
    if m.group(4):
        h = h % 12 + (12 if m.group(4).lower() == 'p' else 0)
    return dt.time(h, int(m.group(2)), int(m.group(3) or 0))


class Watch:
    """Sleep stages and readings of one night. Accepts full ISO times, or HH:MM[:SS] times plus a "night" field."""

    def __init__(self, path):
        try:
            self._load(path)
        except (KeyError, ValueError, TypeError, IndexError, AttributeError) as e:
            raise CpapError(f'{os.path.basename(path)}: unexpected content ({type(e).__name__}: {e})')

    def _load(self, path):
        self.path = path
        try:
            with open(path, encoding='utf-8-sig') as f:
                w = json.load(f)
        except (json.JSONDecodeError, UnicodeDecodeError) as e:
            raise CpapError(f'{os.path.basename(path)}: not valid JSON ({e})')
        if not isinstance(w, dict) or not ('stages' in w or 'sleep_stages' in w):
            raise CpapError(f'{os.path.basename(path)}: not a night file (no "stages")')
        raw = w.get('stages', w.get('sleep_stages')) or []
        self.device = w.get('device') or 'unknown device'
        dates = re.findall(r'\d{4}-\d{2}-\d{2}', str(w.get('night', '')))
        day = dt.date.fromisoformat(dates[0]) if dates else None

        def when(x):
            x = str(x).strip()
            if re.match(r'\d{4}-\d{2}-\d{2}', x):
                return parse_iso(x)
            if day is None:
                raise CpapError(f'{os.path.basename(path)}: clock times without a "night" date')
            t = parse_clock(x)
            return dt.datetime.combine(day if t.hour >= 12 else day + dt.timedelta(days=1), t)

        self.stages = []
        for s in raw:
            a, b, name = (s['start'], s['end'], s['stage']) if isinstance(s, dict) else s[:3]
            key = re.sub(r'[^a-z0-9]', '', str(name).lower())
            if key == 'inbed':
                continue
            if key not in STAGES:
                raise CpapError(f'{os.path.basename(path)}: unknown sleep stage "{name}"')
            a, b = when(a), when(b)
            if b < a and utc_shift(b.date()) != utc_shift(b.date() - dt.timedelta(days=1)) and a - b <= dt.timedelta(hours=1):
                b = a                            # the hour that comes twice when summer time ends
            if b < a:
                raise CpapError(f'{os.path.basename(path)}: a stage ends before it starts ({a} to {b})')
            self.stages.append((a, b, STAGES[key]))
        self.stages.sort()
        self.rr = self._series(w, ('respiratory_rate', 'respiratory_rate_bpm'), when)
        if self.stages:
            self.night = night_of(self.stages[0][0])
        elif day:
            self.night = day.strftime('%Y%m%d')
        else:
            raise CpapError(f'{os.path.basename(path)}: no stages and no "night" date')

    @staticmethod
    def _series(w, keys, when):
        for k in keys:
            if w.get(k):
                pairs = [(x['time'], x['value']) if isinstance(x, dict) else (x[0], x[1]) for x in w[k]]
                return sorted((when(a), float(b)) for a, b in pairs if a is not None and b is not None)
        return []

    def grid(self, base):
        g = np.full(GRID_N, '', dtype=object)
        for a, b, s in self.stages:
            i, j = ((x - base).total_seconds() // GRID_S for x in (a, b))
            g[int(min(max(i, 0), GRID_N)):int(min(max(j, 0), GRID_N))] = s
        return g


def find_watch_files(folder, problems=None):
    """{night: path} for all readable night files. Files with "sleep" in the name that cannot be read go to `problems`."""
    out = {}
    if not folder:
        return out
    if not os.path.isdir(folder):
        raise CpapError(f'Watch folder not found: {folder}')
    for f in sorted(glob.glob(os.path.join(glob.escape(folder), '*.json'))):
        try:
            w = Watch(f)
        except CpapError as e:
            if problems is not None and 'sleep' in os.path.basename(f).lower():
                problems.append(str(e))
            continue
        if w.stages:
            out[w.night] = f
    return out


def fit_clock_breathing(night, watch, reach=180):
    """Clock offset from the breathing rate of a watch. `night` must be loaded with offset 0.

    Returns a dict: offset (CPAP clock minus watch time, minutes), r, diff (mean difference in breaths/min), n and clear.
    The limits come from real nights. Some wrong pairs of nights still look clear (1 in 200 with real nights, up to 1 in 20
    in simulations). That is why the commands also ask for a second night that agrees.
    """
    if len(watch.rr) < 10:
        return None
    rr = night.sig['rr']
    ok = ~np.isnan(rr)
    cs, cn = np.r_[0, np.cumsum(np.where(ok, rr, 0))], np.r_[0, np.cumsum(ok)]
    half = 150 // GRID_S                         # 5-minute mean around each watch reading
    sec = np.array([night.sec(t) for t, _ in watch.rr])
    val = np.array([v for _, v in watch.rr])
    res = []
    for off in range(-reach, reach + 1):
        i = ((sec + off * 60) // GRID_S).astype(int)
        g = (i - half >= 0) & (i + half <= GRID_N)
        i, v = i[g], val[g]
        c = cn[i + half] - cn[i - half]
        q = c >= half
        if q.sum() < 10:
            continue
        v, m = v[q], (cs[i + half] - cs[i - half])[q] / c[q]
        if v.std() > 0 and m.std() > 0:
            res.append((float(np.corrcoef(v, m)[0, 1]), off, int(q.sum()), float(np.abs(v - m).mean())))
    if not res:
        return None
    most = max(x[2] for x in res)
    res = [x for x in res if x[2] >= 0.8 * most]         # a few readings at the edge correlate by chance
    r, off, n, diff = max(res)
    rival = max((x[0] for x in res if abs(x[1] - off) > 10), default=-1)
    clear = r >= 0.7 and diff <= 0.75 and n >= 15 and r - rival >= 0.1 and abs(off) <= reach - 5
    return {'offset': off, 'r': r, 'diff': diff, 'n': n, 'clear': bool(clear)}


# ------------------------------------------------------------------ CSV helpers (chest strap, oximeter)
EPOCH_2000 = 946684800


def to_local(unix, utc_offset_h=None):
    """Unix seconds -> naive local datetime (computer time zone, or a fixed UTC offset in hours)."""
    if utc_offset_h is None:
        return dt.datetime.fromtimestamp(float(unix))
    return dt.datetime(1970, 1, 1) + dt.timedelta(seconds=float(unix) + utc_offset_h * 3600)


def stamp_to_unix(v):
    """Numeric time stamp -> Unix seconds. Polar sensors count nanoseconds from 2000-01-01 UTC."""
    if v > 1.2e18:
        return v / 1e9                           # Unix nanoseconds
    if v > 3e17:
        return v / 1e9 + EPOCH_2000              # nanoseconds since 2000
    if v > 1e15:
        return v / 1e6
    if v > 1e12:
        return v / 1e3
    if v > 1e9:
        return v
    raise CpapError(f'Time stamp {v} is not a known format')


def open_csv(path, key='time'):
    """Return (delimiter, header list, line number of the first data row)."""
    if not os.path.isfile(path):
        raise CpapError(f'File not found: {path}')
    if os.path.getsize(path) == 0:
        raise CpapError(f'{os.path.basename(path)}: the file is empty')
    with open(path, encoding='utf-8-sig', errors='replace') as f:
        lines = [f.readline() for _ in range(30)]
    for i, line in enumerate(lines[:-1]):
        for d in (';', '\t', ','):
            if line.count(d) >= 1 and re.search(key, line, re.I) and not re.match(r'\s*"?\d', line):
                return d, [c.strip().strip('"') for c in line.rstrip('\r\n').split(d)], i + 1
    raise CpapError(f'{os.path.basename(path)}: no header row with a {key.replace("|", " or ")} column was found')


def read_rows(path, delim, first):
    with open(path, encoding='utf-8-sig', errors='replace', newline='') as f:
        for i, r in enumerate(csv.reader(f, delimiter=delim)):
            if i >= first and r:
                yield r
