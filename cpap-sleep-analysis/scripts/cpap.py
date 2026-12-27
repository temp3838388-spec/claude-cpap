"""Command line for the cpap-sleep-analysis skill. Run "python cpap.py COMMAND --help" for the options.

  init        write the settings file after the setup interview
  detect      identify the machine, the nights and the active settings on a card or in a folder
  import      copy new data from the card to the archive (never writes to the card)
  night       report on one night; adds the watch and the chest strap when they are available
  trend       AHI by settings period, before/after a date, and against body weight
  sleep       event rates that count only the time asleep, over all nights with watch data
  clock       measure how far the CPAP clock is from real time
  calibrate   learn the sleep positions from a short chest-strap test
  oximeter    oxygen report from a ring or finger oximeter CSV file
  oscar       trend from an OSCAR "Summary" CSV export (for machines that are not ResMed)
"""
import argparse
import csv
import datetime as dt
import filecmp
import glob
import json
import os
import re
import shutil
import statistics as st
import sys
from collections import Counter

import numpy as np

import cpaplib as C


def out(*a):
    print(*a)


def cfg_of(args):
    cfg = C.load_config(args.config)
    if getattr(args, 'archive', None):
        cfg['archive'] = args.archive
    return cfg


def day(text):
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        raise C.CpapError(f'"{text}" is not a date. Use yyyy-mm-dd.')


# ------------------------------------------------------------------ setup
def cmd_init(args):
    cfg = C.load_config(args.config)
    for key in ('archive', 'sleep_dir'):
        v = getattr(args, key)
        if v:
            cfg[key] = os.path.abspath(os.path.expanduser(v))
            os.makedirs(cfg[key], exist_ok=True)
    for key in ('skip_min', 'clock_offset_min', 'large_leak_lpm'):
        if getattr(args, key) is not None:
            cfg[key] = getattr(args, key)
    if args.clock_offset_min is not None:
        cfg['clock_offset_date'] = dt.date.today().isoformat()
    for n in args.note or []:
        if '=' not in n:
            raise C.CpapError(f'--note needs the form name=text, not "{n}"')
        k, v = n.split('=', 1)
        cfg['notes'][k.strip()] = v.strip()
    C.save_config(args.config, cfg)
    out(f'Saved {C.show_path(os.path.abspath(args.config))}')
    out(C.show_path(json.dumps(cfg, indent=2)))


def cmd_detect(args):
    root = C.find_root(args.path or cfg_of(args)['archive'])
    info = C.machine_info(root)
    nights, flat = C.list_nights(root)
    out(f'Data folder: {C.show_path(root)}')
    out(f'Machine: ResMed {info["product"]} (serial {info["serial"] or "not found"})')
    if not nights:
        raise C.CpapError('The DATALOG folder is empty.')
    out(f'Detailed nights: {len(nights)}, from {nights[0]} to {nights[-1]}' + (' (files are not in one folder per night)' if flat else ''))
    try:
        days = C.read_str(root)
        last = max(days)
        out(f'Daily summaries: {len(days)} days with use, {min(days)} to {last}')
        out(f'Settings on {last}: {C.settings_text(days[last])}')
        newest = dt.datetime.strptime(nights[-1], '%Y%m%d').date()
        if (newest - last).days > 2:
            out(f'NOTE: the summary file STR.edf ends {(newest - last).days} days before the newest night. Copy STR.edf again.')
    except C.CpapError as e:
        out(f'NOTE: {e}')
    try:
        n = C.Night(root, C.parse_night('last', root), 0, 0)
        out(f'Newest night with data: {n.night}, CPAP clock {n.clock(n.sessions[0][0], "%H:%M")} to {n.clock(n.sessions[-1][1], "%H:%M")}. '
            'Ask the user if these times are right: CPAP clocks are often wrong by minutes, or by an hour after a clock change.')
    except C.CpapError as e:
        out(f'NOTE: {e}')


def keep_summary(old, new, keep):
    """Before STR.edf is replaced: save the old file if any of its days is not in the new file or in a saved copy.

    The machine drops days older than about a year, and a formatted card starts with one day. Returns False if the file on
    the card is damaged or older than the archive. Then the archive keeps its own file.
    """
    have, got = C.str_days(old), C.str_days(new)
    os.makedirs(keep, exist_ok=True)
    saved = set().union(*(C.str_days(f) for f in glob.glob(os.path.join(glob.escape(keep), '*.edf*'))))

    def store(f, days):
        base, k = os.path.join(keep, f'STR-{max(days):%Y%m%d}'), 1
        while os.path.exists(base + (f'-{k}' if k > 1 else '') + '.edf'):
            k += 1
        shutil.copy2(f, base + (f'-{k}' if k > 1 else '') + '.edf')
    if not got:
        out('NOTE: STR.edf on the card is damaged or empty. The copy in the archive stays as it is.')
        return False
    if have and max(got) < max(have):
        if got - have - saved:
            store(new, got)
        out('NOTE: the card has an older STR.edf than the archive. The archive keeps its own.')
        return False
    if have - got - saved:
        store(old, have)
    return True


def cmd_import(args):
    cfg = cfg_of(args)
    src = C.find_root(args.card)
    dest = cfg['archive']
    if not dest:
        raise C.CpapError('Set the archive folder first: init --archive FOLDER')
    if os.path.normcase(os.path.abspath(src)) == os.path.normcase(os.path.abspath(dest)):
        raise C.CpapError('The card and the archive are the same folder.')
    os.makedirs(dest, exist_ok=True)
    a, b = C.machine_info(src), C.machine_info(dest)
    if b['serial'] and a['serial'] and a['serial'] != b['serial'] and not args.force:
        raise C.CpapError(f'The card is from another machine ({a["product"]} {a["serial"]}) than the archive ({b["product"]} {b["serial"]}). '
                          'Use a separate archive folder for each machine.')
    copied = size = 0
    old, new, older = os.path.join(dest, 'STR.edf'), os.path.join(src, 'STR.edf'), False
    if os.path.exists(old) and os.path.exists(new) and not filecmp.cmp(old, new, shallow=False):
        older = not keep_summary(old, new, os.path.join(dest, 'STR_Backup'))
    for folder, subs, files in os.walk(src):
        rel = os.path.relpath(folder, src)
        top = rel.split(os.sep)[0]
        if rel != '.' and top.upper() not in ('DATALOG', 'SETTINGS'):
            subs[:] = []
            continue
        for f in files:
            if rel == '.' and (not re.match(r'(STR|Identification)\.', f, re.I) or (older and f.upper().startswith('STR.'))):
                continue
            s, d = os.path.join(folder, f), os.path.join(dest, rel, f)
            n = os.path.getsize(s)
            if os.path.exists(d) and os.path.getsize(d) == n and not f.upper().startswith('STR.'):
                continue
            if os.path.exists(d) and os.path.getsize(d) > n and not f.upper().startswith('STR.'):
                out(f'kept the longer archive copy of {os.path.join(rel, f)}')
                continue
            os.makedirs(os.path.dirname(d), exist_ok=True)
            shutil.copy2(s, d + '.part')
            os.replace(d + '.part', d)
            copied += 1
            size += n
    out(f'Copied {copied} new or changed files ({size / 1e6:.1f} MB) to {C.show_path(dest)}. Nothing was changed on the card.')
    cmd_detect(argparse.Namespace(path=dest, config=args.config, archive=None))


# ------------------------------------------------------------------ one night
def offset_of(cfg, args):
    v = args.offset if getattr(args, 'offset', None) is not None else cfg['clock_offset_min']
    return (0.0, False) if v is None else (float(v), True)


def as_date(night):
    return dt.datetime.strptime(night, '%Y%m%d').date()


class Clock:
    """Finds the clock correction for each night. CPAP clock = real time + offset.

    Order of trust: the stored value; a clear breathing-rate match that another night confirms; one clear match alone.
    A CPAP does not change to summer or winter time by itself, so values are shared only between nights with the same
    time of the year.
    """

    def __init__(self, root, cfg, args, files):
        self.root, self.files, self.fits = root, files, {}
        self.fixed = getattr(args, 'offset', None)
        self.stored, self.known = offset_of(cfg, args)
        try:
            self.measured = dt.date.fromisoformat(cfg['clock_offset_date']) if cfg.get('clock_offset_date') else None
        except (TypeError, ValueError):
            self.measured = None

    def fit(self, night):
        if night not in self.fits:
            self.fits[night] = None
            try:
                w = C.Watch(self.files[night])
                if w.rr:
                    self.fits[night] = C.fit_clock_breathing(C.Night(self.root, night, 0, 0), w)
            except (C.CpapError, KeyError):
                pass
        return self.fits[night]

    def near(self, night, count=10, days=45):
        """Clear matches of the nearest nights as (night, offset), the night itself first."""
        d = as_date(night)
        k = sorted((abs((as_date(x) - d).days), x) for x in self.files)
        k = [x for n, x in k if n <= days and C.utc_shift(as_date(x)) == C.utc_shift(d)][:count]
        return [(x, self.fit(x)['offset']) for x in k if self.fit(x) and self.fit(x)['clear']]

    @staticmethod
    def group(near):
        """The first value, from near to far, that a second night confirms within 4 minutes."""
        for _, a in near:
            same = [b for _, b in near if abs(b - a) <= 4]
            if len(same) >= 2:
                return float(st.median(same)), len(same)
        return None

    def get(self, night):
        """Returns (offset, how it was found, list of warnings). The text starts with NOT if nothing was found."""
        if self.fixed is not None:
            return float(self.fixed), 'given on the command line', []
        f = self.fit(night)
        clear = f and f['clear']
        if self.known:
            off, warn = self.stored, []
            gap = f['offset'] - off if clear else 0
            hours = round(gap / 60)
            if clear and hours and abs(gap - 60 * hours) <= 5:
                return float(f['offset']), f'corrected with the watch breathing rate, r={f["r"]:.2f}', \
                    [f'The CPAP clock moved by {hours:+d} h against the stored {off:g} min, probably a change to summer or winter time. Measure it again with "clock --save".']
            if clear and abs(gap) > 4:
                warn.append(f'The watch suggests {f["offset"]:+d} min, but {off:g} min is stored. The stored value is used. Check it with "clock".')
            if self.measured and not clear and C.utc_shift(self.measured) != C.utc_shift(as_date(night)):
                warn.append('The stored clock correction was measured on the other side of a change to summer or winter time. It can be wrong by an hour.')
            return off, 'stored in the settings', warn
        near = self.near(night)
        g, own = self.group(near), float(f['offset']) if clear else None
        if clear and (not g or abs(g[0] - own) > 4):
            hours = round((own - g[0]) / 60) if g else 0
            if g and not (hours and abs(own - g[0] - 60 * hours) <= 5):
                return g[0], f'corrected with the watch breathing rate, {g[1]} nights near this one agree', \
                    [f'This night alone suggests {own:+.0f} min, but nights near it agree on {g[0]:+.0f} min. Check the times.']
            return own, f'corrected with the watch breathing rate, r={f["r"]:.2f}', \
                ['Only this one night supports this clock correction' + (f'; nights near it agree on {g[0]:+.0f} min' if g else '') + '. More nights with watch data make it certain.']
        if g:
            warn = []
            if not clear and any(abs(o - g[0]) > 4 for _, o in near):
                warn = ['The CPAP clock was changed around this time, so the clock correction of this night is uncertain.']
            return g[0], f'corrected with the watch breathing rate, {g[1]} nights agree', warn
        return 0.0, 'NOT CORRECTED: machine clock used as it is', []


def watch_files(cfg, args):
    problems = []
    files = C.find_watch_files(getattr(args, 'sleep_dir', None) or cfg['sleep_dir'], problems)
    for p in problems:
        out(f'NOTE: watch file skipped: {p}')
    if getattr(args, 'watch', None):
        w = C.Watch(args.watch)
        files[w.night] = args.watch
    return files


def cmd_night(args):
    cfg = cfg_of(args)
    for x in args.strap or []:                       # "night --strap FILE 2025-01-31" puts the date into the file list
        if re.fullmatch(r'\d{4}-?\d{2}-?\d{2}', x) and not os.path.exists(x):
            args.strap.remove(x)
            args.night = x
    root = C.find_root(cfg['archive'])
    night = C.parse_night(args.night, root)
    skip = cfg['skip_min'] if args.skip is None else args.skip
    files = watch_files(cfg, args)
    if args.watch and C.Watch(args.watch).night != night:
        raise C.CpapError(f'{args.watch} is for night {C.Watch(args.watch).night}, not {night}.')
    watch = C.Watch(files[night]) if night in files else None
    clock = Clock(root, cfg, args, files)
    off, source, warnings = clock.get(night)
    strap, matched = None, False

    def rate(x):
        return C.rate_text(C.rates(*x)) if n.events_known else 'events NOT KNOWN'
    n = C.Night(root, night, off, skip, need_flow=bool(args.strap))
    if args.strap:
        import strap as S
        strap = S.Strap(args.strap, n.base, cfg['strap_axes'], args.utc_offset)
        if strap.has_acc:
            m = S.align(n, strap)
            if m:
                matched, warnings = True, []
                off -= m[0] / 60
                n = C.Night(root, night, off, skip)
                source = f'corrected with the chest strap, r={m[1]:.2f} in {m[2]} of {m[3]} windows'
            else:
                warnings.append('The chest movement does not match the CPAP airflow, so body turns at the events are not reported. '
                                'Are the files from this night? Is the time zone right (--utc-offset)? If the CPAP clock can be wrong by more than 90 minutes, run "clock --strap FILE --save" first.')
    stage = watch.grid(n.base) if watch and watch.stages else None
    if C.utc_shift(n.base.date()) != C.utc_shift(n.base.date() + dt.timedelta(days=1)):
        warnings.append('The clocks changed to summer or winter time in this night. Times after the change can be wrong by an hour, so sleep stages are not used.')
        stage = None

    out(f'NIGHT that started on {n.base:%Y-%m-%d}   (all times are real time; CPAP clock - {off:.1f} min; {source})')
    for (a, b), k in zip(n.sessions, n.keep_from):
        out(f'  mask on {n.clock(a, "%H:%M")}-{n.clock(b, "%H:%M")}  {(b - a) / 3600:.1f} h' +
            (f'   analysed from {n.clock(k, "%H:%M")}' if k < b else '   not analysed (shorter than the settling-in time)'))
    if n.damaged:
        out(f'  {len(n.damaged)} damaged or empty files skipped (common when the power is cut at the start of a session)')
    if n.cut:
        warnings.append(f'Incomplete files, so hours and events can be too low: {", ".join(n.cut)}. Import the card again.')
    if not n.events_known:
        warnings.append('The event file of this night is missing or damaged. The number of apneas is NOT known. Import the card again.')
    elif n.on.any():
        try:
            row = C.read_str(root).get(n.base.date())
        except C.CpapError:
            row = None
        found, want = sum(e[2] in C.AHI_CODES for e in n.kept_events(n.on)), row and row['AHI'] * row['hours']
        if row is None and n.lonely:
            warnings.append(f'There is no event file for the session that starts at {", ".join(n.clock(s, "%H:%M") for s in n.lonely)}, so events can be missing.')
        if row and abs(found - want) > max(4, 0.35 * want):
            warnings.append(f'The daily summary of the machine has about {want:.0f} events, but the event file has {found}. Some data is probably missing.')
    for w in warnings:
        out(f'  WARNING: {w}')
    if not n.events_known:
        n.events = []
    hours, total = n.keep.sum() * 2 / 3600, n.on.sum() * 2 / 3600
    out(f'  whole night {total:.1f} h:   {rate((n.kept_events(n.on), total))}')
    if hours < 0.25:
        out('  Less than 15 minutes remain after the settling-in time, so there is no further analysis.')
        return
    kept = n.kept_events()
    out(f'  after the first {skip:g} min of each mask-on, {hours:.1f} h:   {rate((kept, hours))}')

    def stat(k, q=(50, 95), mask=n.keep):
        v = n.sig[k][mask]
        v = v[~np.isnan(v)]
        return [float(np.percentile(v, x)) for x in q] + [float(v.max())] if len(v) else None
    e, i, l = stat('epap'), stat('ipap'), stat('leak')
    if i:
        if e and abs(i[0] - e[0]) > 0.3:
            out(f'  pressure: expiratory median {e[0]:.1f} / 95th {e[1]:.1f} / max {e[2]:.1f}; inspiratory median {i[0]:.1f} / 95th {i[1]:.1f} / max {i[2]:.1f} cmH2O')
        else:
            out(f'  pressure: median {i[0]:.1f} / 95th {i[1]:.1f} / max {i[2]:.1f} cmH2O')
    if l:
        big = (n.sig['leak'][n.keep] >= cfg['large_leak_lpm']).sum() * 2 / 60
        out(f'  leak: median {l[0]:.1f} / 95th {l[1]:.1f} / max {l[2]:.1f} L/min; {big:.0f} min at or above {cfg["large_leak_lpm"]:g}')
    jumps = n.breathing_jumps()
    out(f'  sudden large breaths (possible short awakenings): {len(jumps)}' + (': ' + ', '.join(n.clock(j, '%H:%M') for j in jumps) if jumps else ''))

    if stage is not None:
        out(f'\nSLEEP STAGES from {watch.device}   (only while the mask was on and after the settling-in time)')
        asleep = n.keep & np.isin(stage, C.ASLEEP)
        out(f'  asleep {asleep.sum() * 2 / 3600:.1f} h:   {rate((n.kept_events(asleep), asleep.sum() * 2 / 3600))}')
        for s in ('Core', 'Deep', 'REM', 'Asleep', 'Awake', ''):
            m = n.keep & (stage == s)
            if m.sum() >= 30:
                h = m.sum() * 2 / 3600
                p = stat('epap', mask=m) or stat('ipap', mask=m)
                name = s or 'no watch data'
                out(f'    {name:14s}{h * 60:5.0f} min   {rate((n.kept_events(m), h))}' + (f'   exp. pressure median {p[0]:.1f}' if p else '') + ('   (too short for a rate)' if h < 0.5 else ''))
        fit = clock.fit(night)
        if fit and fit['clear']:
            out(f'  clock check by breathing rate: CPAP clock {fit["offset"]:+d} min against the watch (r={fit["r"]:.2f}, {fit["n"]} readings)')
        if source.startswith('NOT'):
            out('  WARNING: the clocks could not be matched, so events can be in the wrong sleep stage. See "clock --help".')

    marks = {}
    if strap is not None:
        out('\nCHEST STRAP   (position = the position just before the event)')
        for f, s0, length, has_ecg in strap.files:
            out(f'  {os.path.basename(f)}: {s0:%H:%M}-{s0 + dt.timedelta(seconds=length):%H:%M}' + (', with ECG' if has_ecg else ''))
        if strap.has_acc:
            if not cfg['strap_axes']['calibrated']:
                out('  positions use default axes that are NOT calibrated for this user (see "calibrate")')
            pos2 = strap.pos[::S.FS * 2][:C.GRID_N]
            for p in ('back', 'left', 'right', 'stomach', 'upright'):
                m = n.keep & (pos2 == p)
                if m.sum() >= 30:
                    h = m.sum() * 2 / 3600
                    rem = f', REM {(m & (stage == "REM")).sum() * 2 / 60:.0f} min' if stage is not None else ''
                    if not matched:
                        out(f'  {p:8s}{h * 60:5.0f} min')
                        continue
                    ev = [x for x in kept if strap.pos[int(max(0, x[0] - max(x[1], 10) - 5) * S.FS)] == p]
                    out(f'  {p:8s}{h * 60:5.0f} min{rem}   {rate((ev, h))}' + ('   (too short for a rate)' if h < 0.5 else ''))
            for x in kept:
                if x[2] in C.APNEA_CODES and matched:
                    marks[x] = strap.classify(x[0], x[1])[0]
        if marks:
            c = Counter(marks.values())
            turn = {x for x, v in marks.items() if v == 'turn'}
            rest = [x for x in kept if x not in turn]
            out(f'  apneas: {c["turn"]} during a body turn, {c["still"]} without movement, {c["late"]} that ended with movement, {c[None]} not covered' +
                (' (these stay in the numbers below)' if c[None] else ''))
            out(f'  without the turns:   {rate((rest, hours))}')
            if stage is not None and asleep.any():
                a2 = [x for x in n.kept_events(asleep) if x not in turn]
                out(f'  asleep and without the turns:   {rate((a2, asleep.sum() * 2 / 3600))}')

    if args.blocks:
        out('\nHALF HOURS   exp.pressure med/max   breaths/min   leak med/max   flow limit max   snore max   events')
        for b in range(0, C.GRID_N, 900):
            m = np.zeros(C.GRID_N, bool)
            m[b:b + 900] = True
            m &= n.on
            if m.sum() < 30:
                continue
            f = lambda k, g: float(g(n.sig[k][m])) if not np.isnan(n.sig[k][m]).all() else float('nan')
            es = ' '.join(x[2] for x in n.kept_events(m))
            out(f'  {n.clock(b * 2, "%H:%M")}      {f("epap", np.nanmedian):5.1f}/{f("epap", np.nanmax):4.1f}          {f("rr", np.nanmedian):5.1f}      '
                f'{f("leak", np.nanmedian):5.1f}/{f("leak", np.nanmax):5.1f}      {f("fl", np.nanmax):5.2f}         {f("snore", np.nanmax):5.2f}     '
                f'{es if (m & n.keep).any() else "(settling-in time)"}')
    if kept:
        out('\nEVENTS (time = end of the event)')
        for x in kept:
            i = n.at(x[0] - max(x[1], 1))
            row = f'  {n.clock(x[0])}  {x[2]:4s} {x[1]:3.0f} s'
            if not np.isnan(n.sig['epap'][i]):
                row += f'  exp.pressure {n.sig["epap"][i]:4.1f}'
            if stage is not None:
                row += f'  {stage[i] or "no watch data":13s}'
            if strap is not None and strap.has_acc and matched:
                p = strap.pos[int(max(0, x[0] - max(x[1], 10) - 5) * S.FS)]
                row += f'  {p or "-":8s}' + ({'turn': 'BODY TURN', 'late': 'ended with movement', 'still': 'no movement'}.get(marks.get(x), ''))
                hr = strap.hr_rise(x[0])
                if hr == hr:
                    row += f'  heart rate {hr:+.0f}'
            out(row)
    if args.plot:
        plot_night(args.plot, n, stage, strap)
        out(f'\nChart saved: {os.path.abspath(args.plot)}')


def plot_night(path, n, stage, strap):
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
    except ImportError:
        raise C.CpapError('The chart needs matplotlib: python -m pip install matplotlib')
    if os.path.splitext(path)[1].lower() not in ('.png', '.pdf', '.svg', '.jpg'):
        raise C.CpapError('The chart file must end with .png, .pdf, .svg or .jpg')
    rows = ['pressure', 'leak'] + (['stage'] if stage is not None else []) + (['position'] if strap is not None and strap.has_acc else [])
    fig, axs = plt.subplots(len(rows), 1, figsize=(12, 2.1 * len(rows) + 0.6), sharex=True)
    x = np.array([n.base + dt.timedelta(seconds=2 * i) for i in range(C.GRID_N)])
    for ax, r in zip(np.atleast_1d(axs), rows):
        if r == 'pressure':
            ax.plot(x, n.sig['ipap'], color='#7aa6d8', lw=1, label='inspiratory')
            ax.plot(x, n.sig['epap'], color='#1f4e8c', lw=1, label='expiratory')
            top = np.nanmax(n.sig['ipap'])
            for c, col in (('OA', '#c0392b'), ('CA', '#8e44ad'), ('H', '#e67e22'), ('UA', '#7f8c8d')):
                e = [n.base + dt.timedelta(seconds=v[0]) for v in n.events if v[2] == c]
                if e:
                    ax.plot(e, [top + 1] * len(e), 'v', color=col, ms=6, label=C.EVENT_NAMES[c])
            ax.set_ylabel('cmH2O')
            ax.legend(loc='upper left', fontsize=7, ncol=6, frameon=False)
            ax.set_ylim(bottom=max(0, np.nanmin(n.sig['epap'] if not np.isnan(n.sig['epap']).all() else n.sig['ipap']) - 1), top=top + 3.5)
        elif r == 'leak':
            ax.plot(x, n.sig['leak'], color='#5d6d7e', lw=1)
            ax.set_ylabel('leak L/min')
        else:
            names = ['Deep', 'Core', 'Asleep', 'REM', 'Awake'] if r == 'stage' else ['upright', 'stomach', 'right', 'left', 'back']
            v = stage if r == 'stage' else strap.pos[::50][:C.GRID_N]
            y = np.full(C.GRID_N, np.nan)
            for k, name in enumerate(names):
                y[v == name] = k
            used = [k for k in range(len(names)) if (y == k).any()]
            ax.plot(x, y, color='#1e8449', lw=2)
            ax.set_yticks(used, [names[k] for k in used])
    a, b = n.sessions[0][0] - 600, n.sessions[-1][1] + 600
    axs = np.atleast_1d(axs)
    axs[-1].set_xlim(n.base + dt.timedelta(seconds=a), n.base + dt.timedelta(seconds=b))
    import matplotlib.dates as md
    axs[-1].xaxis.set_major_formatter(md.DateFormatter('%H:%M'))
    axs[0].set_title(f'Night of {n.base:%Y-%m-%d}', loc='left', fontsize=11)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


# ------------------------------------------------------------------ longer periods
def wmean(rows, k):
    v = [(r[k], r['hours']) for r in rows if r[k] == r[k]]
    return sum(a * h for a, h in v) / sum(h for _, h in v) if v else float('nan')


def period_line(name, rows):
    return (f'{name:28s}{len(rows):4d} nights {sum(r["hours"] for r in rows):7.1f} h   AHI {wmean(rows, "AHI"):5.2f} (median {st.median(r["AHI"] for r in rows):.2f})   ' +
            '  '.join(f'{n} {wmean(rows, k):.2f}' for n, k in (('OA', 'OAI'), ('CA', 'CAI'), ('H', 'HI'), ('UA', 'UAI')) if wmean(rows, k) == wmean(rows, k)) +
            (f'   leak 95th {wmean(rows, "leak95"):.0f}' if wmean(rows, 'leak95') == wmean(rows, 'leak95') else ''))


def compare(a, b, la, lb):
    if not a or not b:
        out('Not enough nights to compare.')
        return
    p = C.permutation_p([r['AHI'] for r in a], [r['AHI'] for r in b])
    out(f'\nCOMPARISON  {la} -> {lb}:  AHI {wmean(a, "AHI"):.2f} -> {wmean(b, "AHI"):.2f}')
    if p != p:
        out('  Fewer than 3 nights in one group: no conclusion is possible.')
        return
    out(f'  randomly mixed nights differ this much in {100 * p:.1f}% of the cases'.replace(' 0.0%', ' less than 0.1%') + ('  (likely a real difference)' if p < 0.05 else '  (can be normal night-to-night variation)'))
    if min(len(a), len(b)) < 14:
        out('  One group has fewer than 14 nights, so treat this as preliminary.')
    x = [r['AHI'] for r in a]
    k = len(b)
    if len(x) >= 2 * k:
        runs = [np.mean(x[i:i + k]) for i in range(len(x) - k + 1)]
        out(f'  runs of {k} nights in the first group that were as good or better: {sum(v <= np.mean([r["AHI"] for r in b]) for v in runs)} of {len(runs)}')


def report_trend(days, args):
    ds = [d for d in sorted(days) if days[d]['hours'] >= args.min_hours and (not args.start or d >= day(args.start)) and (not args.end or d <= day(args.end))]
    if not ds:
        raise C.CpapError('No nights in this period.')
    rows = [days[d] for d in ds]
    out(f'{ds[0]} to {ds[-1]}, nights with at least {args.min_hours:g} h. AHI = machine count, all time with the mask on.')
    out(period_line('all', rows))
    if any(r.get('settings') for r in rows):
        out('\nBY SETTINGS PERIOD')
        periods, cur = [], None
        for d in ds:
            s = C.settings_text(days[d])
            if s != cur:
                periods.append((s, d, []))
                cur = s
            periods[-1][2].append(d)
        for s, d, dd in periods:
            out(f'{s}')
            out('  ' + period_line(f'{dd[0]} to {dd[-1]}', [days[x] for x in dd]))
        if len(periods) > 1 and not args.split:
            a, b = periods[-2], periods[-1]
            compare([days[x] for x in a[2]], [days[x] for x in b[2]], 'previous settings', 'current settings')
    if args.split:
        s = day(args.split)
        a, b = [days[d] for d in ds if d < s], [days[d] for d in ds if d >= s]
        if a and b:
            out('')
            out(period_line(f'before {s}', a))
            out(period_line(f'from {s}', b))
        compare(a, b, f'before {s}', f'from {s}')
    if args.monthly:
        out('\nBY MONTH')
        m = {}
        for d in ds:
            m.setdefault(f'{d:%Y-%m}', []).append(days[d])
        for k in sorted(m):
            out(period_line(k, m[k]))
    if getattr(args, 'weight', None):
        weight_report(args.weight, {d: days[d] for d in ds})


def read_dates(texts, path):
    """Dates in one consistent format. dd/mm and mm/dd are told apart by the values; if that fails, stop."""
    parts = []
    for x in texts:
        m = re.search(r'(\d{1,4})[-/.](\d{1,2})[-/.](\d{1,4})', x)
        parts.append(tuple(int(v) for v in m.groups()) if m else None)
    ok = [p for p in parts if p]
    if not ok:
        raise C.CpapError(f'{path}: no dates found in the date column')
    if all(p[0] > 31 for p in ok):
        order = (0, 1, 2)
    elif max(p[0] for p in ok) > 12 and min(p[2] for p in ok) > 31:
        order = (2, 1, 0)
    elif max(p[1] for p in ok) > 12 and min(p[2] for p in ok) > 31:
        order = (2, 0, 1)
    else:
        raise C.CpapError(f'{path}: the order of day, month and year is not clear. Change the dates to yyyy-mm-dd.')
    res = []
    for p in parts:
        try:
            y, m, d = (p[i] for i in order)
            res.append(dt.date(y + 2000 if y < 100 else y, m, d))
        except (TypeError, ValueError):
            res.append(None)
    return res


def read_weight(path):
    """Weight readings from JSON ({"weight": [{"date", "value", "unit"}]}) or CSV with a date and a weight column.

    Returns ({date: weight}, unit). All values get the unit of the newest reading.
    """
    if not os.path.isfile(path):
        raise C.CpapError(f'File not found: {path}')
    raw = []                                         # (date text, number, unit)
    if path.lower().endswith('.json'):
        try:
            with open(path, encoding='utf-8-sig') as f:
                j = json.load(f)
            for x in (j.get('weight') if isinstance(j, dict) else j) or []:
                if x.get('date') and x.get('value') is not None:
                    raw.append((str(x['date'])[:10], float(x['value']), str(x.get('unit') or '')))
        except (ValueError, AttributeError, TypeError) as e:
            raise C.CpapError(f'{path}: not a weight file ({e})')
    else:
        delim, head, first = C.open_csv(path, r'date|time')
        kd = next((i for i, h in enumerate(head) if re.search('date|time', h, re.I)), None)
        no = 'target|goal|ideal|lean|fat|muscle|bone|water|free|index|unit|change|diff'
        kw = [i for i, h in enumerate(head) if re.search('weight', h, re.I) and not re.search(no, h, re.I)] or \
             [i for i, h in enumerate(head) if re.search('mass', h, re.I) and not re.search(no, h, re.I)]
        if kd is None or not kw:
            raise C.CpapError(f'{path}: needs a date column and a weight column. Header: {head}')
        ku = next((i for i, h in enumerate(head) if re.search('unit', h, re.I)), None)
        for r in C.read_rows(path, delim, first):
            if len(r) <= max(kd, kw[0]):
                continue
            m = re.search(r'(\d+(?:[.,]\d+)?)\s*([a-z]*)', r[kw[0]], re.I)
            if m:                                    # the unit next to the number counts first, then a unit column, then the header
                raw.append((r[kd], float(m.group(1).replace(',', '.')), m.group(2) or (r[ku] if ku is not None and len(r) > ku else '') or head[kw[0]]))
    unit_of = lambda u: 'lb' if re.search(r'\blbs?\b|pound', u, re.I) else 'kg' if re.search(r'kg|kilo', u, re.I) else 'st' if re.search(r'\bst\b|stone', u, re.I) else ''
    if any(unit_of(u) == 'st' for _, _, u in raw):
        raise C.CpapError(f'{path}: weights in stone are not supported. Export them in kg or lb.')
    if any(unit_of(u) == 'lb' and re.search('kg', u, re.I) for _, _, u in raw):
        raise C.CpapError(f'{path}: the unit can be kg or lb. Keep only one of them in the header.')
    if len({bool(unit_of(u)) for _, _, u in raw}) > 1:
        raise C.CpapError(f'{path}: some readings have a unit and others do not. Add the unit (kg or lb) to all of them.')
    dates = read_dates([r[0] for r in raw], path) if raw else []
    if any(d and d > dt.date.today() + dt.timedelta(days=1) for d in dates):
        raise C.CpapError(f'{path}: some dates are in the future. Is the order of day, month and year right? Use yyyy-mm-dd.')
    rows = sorted((d, v, unit_of(u)) for d, (_, v, u) in zip(dates, raw) if d)
    if not rows:
        raise C.CpapError(f'{path}: no weight readings found')
    unit = rows[-1][2]
    res = {}
    for d, v, u in rows:
        if u and unit and u != unit:
            v *= 0.45359237 if unit == 'kg' else 2.20462262
        if 25 <= v <= (770 if unit != 'kg' else 350):
            res.setdefault(d, []).append(v)
    if not res:
        raise C.CpapError(f'{path}: no weight between 25 and 350 kg. Is this the right column?')
    return {d: st.mean(v) for d, v in res.items()}, unit or '(unit not stated)'


def weight_report(path, days):
    w, unit = read_weight(path)
    ds = sorted(w)
    out(f'\nWEIGHT: {len(ds)} days with a reading, {min(w.values()):.1f} to {max(w.values()):.1f} {unit}; newest {w[ds[-1]]:.1f} {unit} on {ds[-1]}')
    pairs = []
    for d in days:
        n = min(ds, key=lambda x: abs((x - d).days))
        if abs((n - d).days) <= 10:
            pairs.append((w[n], days[d]))
    if len(pairs) < 20:
        out(f'  Only {len(pairs)} nights have a weight within 10 days. That is too few to compare with the AHI.')
        return
    rank = lambda v: np.array([np.mean(np.where(np.sort(v) == x)[0]) for x in v])
    a, b = np.array([p[0] for p in pairs]), np.array([p[1]['AHI'] for p in pairs])
    r = np.corrcoef(rank(a), rank(b))[0, 1] if np.std(a) > 0 and np.std(b) > 0 else float('nan')
    out(f'  {len(pairs)} nights with a weight within 10 days; rank correlation with the AHI {r:+.2f} (0 = no relation)')
    med = np.median(a)
    lo, hi = [p for p in pairs if p[0] <= med], [p for p in pairs if p[0] > med]
    for name, g in (('lighter half', lo), ('heavier half', hi)):
        if g:
            out(f'  {name}: {len(g)} nights, mean weight {np.mean([p[0] for p in g]):.1f} {unit}, AHI {wmean([p[1] for p in g], "AHI"):.2f}')
    out('  Settings changes during these months can hide or imitate an effect. Use --start and --end to stay within one settings period.')


def cmd_trend(args):
    report_trend(C.read_str(C.find_root(cfg_of(args)['archive'])), args)


def cmd_oscar(args):
    days = {}
    with open(args.csv, encoding='utf-8-sig', errors='replace', newline='') as f:
        rd = csv.DictReader(f)
        head = rd.fieldnames or []
        if not {'Date', 'AHI', 'Total Time', 'Session Count'} <= set(head):
            raise C.CpapError('This is not a daily export from OSCAR. In OSCAR, set the language to English, then use File > Export Data > '
                              f'CSV Export Wizard and choose "Daily", not "Sessions" or "Details". Header: {head[:6]}')
        find = lambda *p: next((h for h in head if h.endswith('Count') and any(re.match(x, h, re.I) for x in p)), None)
        cols = {'OAI': [find('OA\\b', 'Obstructive')], 'CAI': [find('CA\\b', 'Clear', 'Central')], 'HI': [find('H\\b', 'Hypopnea')],
                'UAI': [find('UA\\b', 'Unclass'), find('A\\b', 'Apnea\\b')]}
        cols = {k: [c for c in v if c] for k, v in cols.items()}
        for r in rd:
            try:
                h, m, s = (int(x) for x in r['Total Time'].split(':'))
                hours = h + m / 60 + s / 3600
                d = dt.date.fromisoformat(r['Date'])
                ahi = float(r['AHI'])
            except (ValueError, AttributeError):
                continue
            if hours <= 0:
                continue
            row = {'hours': hours, 'AHI': ahi, 'leak95': float('nan'), 'leak50': float('nan'), 'mode': None, 'settings': {}}
            for k, cc in cols.items():
                try:
                    row[k] = sum(float(r[c] or 0) for c in cc) / hours if cc else float('nan')
                except (TypeError, ValueError):
                    row[k] = float('nan')
            days[d] = row
    if not days:
        raise C.CpapError('The file has no days with use.')
    out('Columns used: ' + ', '.join(f'{k} = {" + ".join(v) or "not in the file"}' for k, v in cols.items()))
    report_trend(days, args)


def cmd_sleep(args):
    cfg = cfg_of(args)
    root = C.find_root(cfg['archive'])
    watch = watch_files(cfg, args)
    if not watch:
        raise C.CpapError('No readable night files from a watch or ring were found. Set the folder with: init --sleep-dir FOLDER')
    clock = Clock(root, cfg, args, watch)
    skip = cfg['skip_min'] if args.skip is None else args.skip
    split = day(args.split) if args.split else None
    try:
        days = C.read_str(root)
    except C.CpapError:
        days = {}
    groups, notes = {}, []
    out('clock = CPAP clock minus real time in minutes')
    out('night       clock   all h  events/h | asleep h  events/h   OA  CA   H | REM h  events/h')
    for night, path in sorted(watch.items()):
        d = dt.datetime.strptime(night, '%Y%m%d').date()
        if (args.start and d < day(args.start)) or (args.end and d > day(args.end)):
            continue
        if args.exclude and d.isoformat() in args.exclude:
            out(f'{d}   excluded')
            continue
        if C.utc_shift(d) != C.utc_shift(d + dt.timedelta(days=1)):
            out(f'{d}   skipped: the clocks changed to summer or winter time in this night')
            continue
        off, source, warn = clock.get(night)
        if source.startswith('NOT'):
            out(f'{d}   skipped: the CPAP clock could not be corrected (see "clock --help")')
            continue
        notes += [f'{d}: {w}' for w in warn]
        try:
            n = C.Night(root, night, off, skip)
        except C.CpapError as e:
            out(f'{d}   skipped: {e}')
            continue
        if not n.events_known:
            out(f'{d}   skipped: the event file is missing or damaged')
            continue
        g = C.Watch(path).grid(n.base)
        masks = {'all': n.keep, 'asleep': n.keep & np.isin(g, C.ASLEEP), 'REM': n.keep & (g == 'REM'), 'Core': n.keep & (g == 'Core'), 'Deep': n.keep & (g == 'Deep')}
        row = {k: (m.sum() * 2 / 3600, n.kept_events(m)) for k, m in masks.items()}
        if row['all'][0] < 0.5:
            out(f'{d}   skipped: less than 30 minutes after the settling-in time')
            continue
        r = {k: C.rates(v[1], v[0]) for k, v in row.items()}
        out(f'{d} {off:+6.0f} {row["all"][0]:6.1f}   {r["all"]["AHI"][1]:6.2f}  |  {row["asleep"][0]:5.1f}    {r["asleep"]["AHI"][1]:6.2f}  {r["asleep"]["OA"][0]:4d}{r["asleep"]["CA"][0]:4d}{r["asleep"]["H"][0]:4d} | {row["REM"][0]:4.1f}   {r["REM"]["AHI"][1]:6.2f}')
        key = (f'before {split}' if d < split else f'from {split}') if split else (C.settings_text(days[d]) if d in days else 'settings unknown')
        groups.setdefault(key, []).append(row)
    for w in notes:
        out(f'WARNING: {w}')
    if not groups:
        raise C.CpapError('No night could be analysed.')
    for key, rows in groups.items():
        out(f'\n{key}   ({len(rows)} nights)')
        for k in ('all', 'asleep', 'Core', 'Deep', 'REM'):
            h = sum(r[k][0] for r in rows)
            if h > 0:
                out(f'  {k:7s}{h:6.1f} h   {C.rate_text(C.rates([e for r in rows for e in r[k][1]], h))}')


def cmd_clock(args):
    cfg = cfg_of(args)
    root = C.find_root(cfg['archive'])
    if args.strap:
        import strap as S
        night = C.parse_night(args.night, root)
        off = float(cfg['clock_offset_min'] or 0)
        n = C.Night(root, night, off, 0, need_flow=True)
        m = S.align(n, S.Strap(args.strap, n.base, cfg['strap_axes'], args.utc_offset), args.search)
        if not m:
            raise C.CpapError('No match between the chest movement and the CPAP airflow. Check that both are from the same night, or use a larger --search.')
        value = round(off - m[0] / 60, 2)
        out(f'Night {night}: CPAP clock = real time {value:+.2f} min (chest strap, r={m[1]:.2f}, {m[2]} of {m[3]} windows agree)')
        ok = True
    else:
        files = watch_files(cfg, args)
        if args.watch:
            files = {C.Watch(args.watch).night: args.watch}
        if args.night and not args.watch:
            k = C.parse_night(args.night, root)
            files = {k: files[k]} if k in files else {}
        if not files:
            raise C.CpapError('No watch night file for this. The measurement needs breathing-rate readings from a watch, or a chest strap.')
        good, order = [], []
        for night, path in sorted(files.items())[-args.nights:]:
            w = C.Watch(path)
            if not w.rr:
                out(f'{night}: no breathing-rate readings in {os.path.basename(path)}')
                continue
            try:
                fit = C.fit_clock_breathing(C.Night(root, night, 0, 0), w)
            except C.CpapError as e:
                out(f'{night}: {e}')
                continue
            if not fit:
                out(f'{night}: too few readings while the mask was on')
                continue
            if fit['clear']:
                out(f'{night}: CPAP clock = real time {fit["offset"]:+d} min   r={fit["r"]:.2f}, mean difference {fit["diff"]:.2f} breaths/min, {fit["n"]} readings')
                good.append(fit['offset'])
                order.insert(0, (night, fit['offset']))          # newest first
            else:
                out(f'{night}: no clear match, ignored')
        if not good:
            raise C.CpapError('No night gives a clear result. Compare the clock on the CPAP screen with a phone instead, and use: init --clock-offset-min MINUTES')
        g = Clock.group(order)
        ok = bool(g) and abs(order[0][1] - g[0]) <= 4 and g[1] >= 0.6 * len(good)
        value = g[0] if g else 0.0
        out(f'\nMedian of {g[1]} nights that agree: CPAP clock = real time {value:+.0f} min' if ok else
            '\nOnly one night has a clear match. Two are necessary for a stored value.' if len(good) == 1 else
            '\nThe nights do not agree. The clock was probably changed, or a change to summer or winter time lies between them. '
            'Use fewer nights (--nights 3), or measure single nights.')
    if args.save:
        if not ok:
            raise C.CpapError('Not saved.')
        full = C.load_config(args.config)
        full['clock_offset_min'] = value
        full['clock_offset_date'] = as_date(night).isoformat()
        C.save_config(args.config, full)
        out(f'Saved clock_offset_min = {value:g}')


def cmd_calibrate(args):
    import strap as S
    order = [x.strip().lower() for x in args.order.split(',') if x.strip()]
    bad = set(order) - {'back', 'left', 'right', 'stomach', 'upright'}
    if bad:
        raise C.CpapError(f'Unknown position: {", ".join(sorted(bad))}')
    axes, found = S.calibrate(args.file, order)
    for name, (a, b, v) in found:
        out(f'  {name:8s} {a:4d}-{b:<4d} s   X Y Z = {v}')
    out(f'Axes: {axes}')
    cfg = C.load_config(args.config)
    cfg['strap_axes'] = axes
    C.save_config(args.config, cfg)
    out(f'Saved in {os.path.abspath(args.config)}')


# ------------------------------------------------------------------ oximeter
DATE_FORMATS = ('%Y-%m-%d', '%Y/%m/%d', '%d/%m/%Y', '%m/%d/%Y', '%d.%m.%Y', '%b %d %Y', '%b %d, %Y', '%d %b %Y', '%m-%d-%Y', '%d-%m-%Y', '%Y.%m.%d')
CLOCK_FORMATS = ('%H:%M:%S', '%I:%M:%S %p', '%H:%M', '%I:%M %p')
TIME_FORMATS = tuple(f'{d} {c}' for d in DATE_FORMATS for c in CLOCK_FORMATS) + tuple(f'{c} {d}' for d in DATE_FORMATS for c in CLOCK_FORMATS)


def read_oximeter(path, time_format=None, date=None):
    delim, head, first = C.open_csv(path)
    low = [h.lower() for h in head]
    kt = next((i for i, h in enumerate(low) if 'time' in h), None)
    kd = next((i for i, h in enumerate(low) if re.fullmatch(r'\W*date\W*', h)), None)
    ks = next((i for i, h in enumerate(low) if re.search(r'spo2|oxygen|o2 ?sat|saturation', h) and 'remind' not in h), None)
    kp = next((i for i, h in enumerate(low) if re.search(r'pulse|heart|^hr|bpm', h) and 'remind' not in h), None)
    if ks is None:
        raise C.CpapError(f'{path}: no oxygen column. Header: {head}')
    rows = [r for r in C.read_rows(path, delim, first) if len(r) > max(kt, ks, kd or 0)]
    if not rows:
        raise C.CpapError(f'{path}: no data rows')

    def text(r):
        x = (r[kd].strip() + ' ' if kd is not None else '') + r[kt].strip().replace('T', ' ').replace('\u202f', ' ')
        return re.sub(r'(:\d{2})[.,]\d+', r'\1', x)
    texts = [text(r) for r in rows]
    bare = re.fullmatch(r'\d{1,2}:\d{2}(:\d{2})?( ?[AaPp][Mm])?', texts[0])
    if bare and not date:
        raise C.CpapError(f'The file has times but no date ("{texts[0]}"). Give the date of the first reading with --date yyyy-mm-dd.')
    if bare and date:
        start = day(date)
        texts = [f'{start} {x}' for x in texts]
        time_format = '%Y-%m-%d ' + time_format if time_format and '%d' not in time_format else time_format
    fits, long = [], False
    for f in ([time_format] if time_format else TIME_FORMATS):
        try:
            a, b = dt.datetime.strptime(texts[0], f), dt.datetime.strptime(texts[-1], f)
        except ValueError:
            continue
        if (bare and date) or abs(b - a) < dt.timedelta(days=2):
            fits.append((f, a))
        else:
            long = True
    if long and not fits:
        raise C.CpapError(f'{path}: the file is longer than two days ("{texts[0]}" to "{texts[-1]}"). Export one night at a time.')
    if not fits:
        raise C.CpapError(f'The time "{texts[0]}" is not in a known format' + (f' and does not fit "{time_format}"' if time_format else '') + '. Example: --time-format "%H:%M:%S %d/%m/%Y".')
    if len({a for _, a in fits}) > 1:
        raise C.CpapError(f'The date in "{texts[0]}" can be read as {" or ".join(sorted({a.date().isoformat() for _, a in fits}))}. Choose with --time-format "{fits[0][0]}" or "{fits[-1][0]}".')
    data, shift, last = [], dt.timedelta(0), None
    for r, x in zip(rows, texts):
        try:
            v = float(r[ks].replace('%', '').strip())
            when = dt.datetime.strptime(x, fits[0][0]) + shift
        except ValueError:
            continue
        if bare and date and last and when < last - dt.timedelta(hours=6):
            shift += dt.timedelta(days=1)            # past midnight
            when += dt.timedelta(days=1)
        last = when
        if not 50 <= v <= 100:
            continue                                 # finger or ring removed
        try:
            data.append((when, v, float(re.sub(r'[^\d.]', '', r[kp])) if kp is not None else float('nan')))
        except (ValueError, IndexError):
            data.append((when, v, float('nan')))
    if len(data) < 60:
        raise C.CpapError(f'{path}: fewer than 60 valid readings (an oxygen value between 50 and 100)')
    data.sort(key=lambda q: q[0])                    # some apps write the newest reading first
    return [q[0] for q in data], np.array([q[1] for q in data]), np.array([q[2] for q in data])


def cmd_oximeter(args):
    t, s, p = read_oximeter(args.csv, args.time_format, args.date)
    sec = np.array([(x - t[0]).total_seconds() for x in t])
    step = float(np.median(np.diff(sec)))
    if step == 0 and sec[-1] > 0:                    # times without seconds: spread the readings inside each minute
        at, first, n = np.unique(sec, return_index=True, return_counts=True)
        unit = float(np.min(np.diff(at)))
        full = np.max(n)                             # the first and last minute can be incomplete
        pos = np.arange(len(sec)) - np.repeat(first, n)
        pos[:n[0]] += full - n[0]
        sec = sec + pos * unit / full
        t = [t[0] + dt.timedelta(seconds=float(x)) for x in sec]
        sec = sec - sec[0]
        step = float(np.median(np.diff(sec)))
    if step <= 0:
        raise C.CpapError('The time column does not advance.')
    dur = np.minimum(np.diff(sec, append=sec[-1] + step), 5 * step)
    hours = dur.sum() / 3600
    out(f'OXYGEN {t[0]:%Y-%m-%d %H:%M} to {t[-1]:%H:%M}: {hours:.1f} h of valid data, one reading every {step:g} s')
    order = np.argsort(s)
    cum = np.cumsum(dur[order]) / dur.sum()
    out(f'  SpO2 median {s[order][np.searchsorted(cum, 0.5)]:.0f}%, lowest {s.min():.0f}%')
    for lim in (90, 88):
        out(f'  below {lim}%: {dur[s < lim].sum() / 60:.1f} min ({100 * dur[s < lim].sum() / dur.sum():.1f}% of the time)')
    drops = {3: [], 4: []}
    for need, lst in drops.items():
        i, w = 0, max(1, int(120 / step))
        while i < len(s):
            a = s[max(0, i - w):i]
            if len(a) >= max(2, w // 4) and s[i] <= np.percentile(a, 80) - need:
                j = i
                while j + 1 < len(s) and s[j + 1] <= np.percentile(a, 80) - need and sec[j + 1] - sec[j] <= 5 * step:
                    j += 1
                if sec[j] - sec[i] + step >= min(8, 2 * step):
                    lst.append((i, j, float(s[i:j + 1].min())))
                i = j + 1
            else:
                i += 1
        out(f'  drops of {need}% or more: {len(lst)} ({len(lst) / hours:.1f} per hour)')
    if step > 5:
        out(f'  NOTE: with {step:g} seconds between readings, most short drops are missed. Do not use the number of drops.')
    if not np.isnan(p).all():
        out(f'  pulse median {np.nanmedian(p):.0f}, range {np.nanpercentile(p, 1):.0f}-{np.nanpercentile(p, 99):.0f}')
    cfg = cfg_of(args)
    if not cfg['archive'] or args.no_cpap:
        return
    root = C.find_root(cfg['archive'])
    night = C.night_of(t[0])
    off, source, warn = Clock(root, cfg, args, watch_files(cfg, args)).get(night)
    try:
        n = C.Night(root, night, off, cfg['skip_min'] if args.skip is None else args.skip)
    except C.CpapError as e:
        out(f'  No CPAP data to pair with: {e}')
        return
    if source.startswith('NOT'):
        out('\nThe CPAP clock is not corrected, so oxygen drops and events are not paired. See "clock --help".')
        return
    if not n.events_known:
        out('\nThe event file of this night is missing or damaged, so there is no pairing.')
        return
    out(f'\nCPAP clock - {off:.1f} min; {source}')
    for w in warn:
        out(f'WARNING: {w}')
    x = np.array([n.sec(v) for v in t])
    out('\nBREATHING EVENTS AND OXYGEN (lowest value from the start of the event to 45 s after its end)')
    falls, ev = [], [e for e in n.kept_events() if e[2] in C.AHI_CODES]
    for e in ev:
        a = s[(x >= e[0] - e[1] - 60) & (x < e[0] - e[1])]
        b = s[(x >= e[0] - e[1]) & (x <= e[0] + 45)]
        if len(a) and len(b):
            falls.append(float(np.median(a) - b.min()))
            out(f'  {n.clock(e[0])}  {e[2]:3s} {e[1]:3.0f} s   {np.median(a):.0f}% -> {b.min():.0f}%')
    if falls:
        out(f'  {len(falls)} of {len(ev)} events have oxygen data; {sum(f >= 3 for f in falls)} had a drop of 3% or more; median drop {np.median(falls):.1f}%')
    near = sum(any(e[0] - e[1] - 10 <= x[i] <= e[0] + 60 for e in n.events) for i, _, _ in drops[3])
    out(f'  {near} of {len(drops[3])} drops of 3% are near a CPAP event. The others can come from movement, low blood flow in the finger, or events that the machine did not count.')


# ------------------------------------------------------------------ arguments
def main(argv=None):
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--config', default='cpap-config.json', help='settings file (default: cpap-config.json in the current folder)')
    common.add_argument('--debug', action='store_true', help=argparse.SUPPRESS)
    common.add_argument('--archive', help='data folder; replaces the one in the settings file')
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)

    def add(name, fn, text):
        p = sub.add_parser(name, parents=[common], help=text, description=text)
        p.set_defaults(fn=fn)
        return p

    def period(p):
        p.add_argument('--start', help='first night, yyyy-mm-dd')
        p.add_argument('--end', help='last night, yyyy-mm-dd')
        p.add_argument('--split', help='compare the nights before this date with the nights from this date')

    p = add('init', cmd_init, 'Create or update the settings file. Only the given options change.')
    p.add_argument('--sleep-dir', help='folder for night files from a watch or ring')
    p.add_argument('--skip-min', type=float, help='minutes to ignore after each mask-on (default 30)')
    p.add_argument('--clock-offset-min', type=float, help='CPAP clock minus real time, in minutes')
    p.add_argument('--large-leak-lpm', type=float, help='large leak limit in L/min (default 24)')
    p.add_argument('--note', action='append', help='name=text from the interview, for example --note "devices=watch, oximeter"')
    p = add('detect', cmd_detect, 'Identify the machine and the data.')
    p.add_argument('path', nargs='?', help='card or folder (default: the archive)')
    p = add('import', cmd_import, 'Copy new data from the card to the archive.')
    p.add_argument('card', help='card drive or folder')
    p.add_argument('--force', action='store_true', help='allow a card from another machine')
    p = add('night', cmd_night, 'Report on one night.')
    p.add_argument('night', nargs='?', default='last', help='date on which the night STARTED, yyyy-mm-dd (default: last)')
    p.add_argument('--watch', help='night file from a watch (default: found in the sleep folder)')
    p.add_argument('--strap', nargs='+', help='one or more chest-strap CSV files')
    p.add_argument('--utc-offset', type=float, help='hours from UTC for the strap file, if this computer is in another time zone')
    p.add_argument('--offset', type=float, help='CPAP clock minus real time, in minutes')
    p.add_argument('--skip', type=float, help='minutes to ignore after each mask-on')
    p.add_argument('--blocks', action='store_true', help='add a table with one line per half hour')
    p.add_argument('--plot', metavar='FILE.png', help='save a chart')
    p = add('trend', cmd_trend, 'AHI over longer periods.')
    period(p)
    p.add_argument('--monthly', action='store_true')
    p.add_argument('--weight', help='JSON or CSV file with body weight')
    p.add_argument('--min-hours', type=float, default=2, help='ignore shorter nights (default 2)')
    p = add('oscar', cmd_oscar, 'Trend from an OSCAR Summary (Daily) CSV export.')
    p.add_argument('csv')
    period(p)
    p.add_argument('--monthly', action='store_true')
    p.add_argument('--weight', help='JSON or CSV file with body weight')
    p.add_argument('--min-hours', type=float, default=2)
    p = add('sleep', cmd_sleep, 'Event rates during sleep, over all nights with watch data.')
    period(p)
    p.add_argument('--sleep-dir')
    p.add_argument('--offset', type=float)
    p.add_argument('--skip', type=float)
    p.add_argument('--exclude', nargs='*', help='nights to leave out, yyyy-mm-dd')
    p = add('clock', cmd_clock, 'Measure the error of the CPAP clock.')
    p.add_argument('night', nargs='?', help='one night only (default: the newest nights with watch data)')
    p.add_argument('--watch')
    p.add_argument('--sleep-dir')
    p.add_argument('--strap', nargs='+')
    p.add_argument('--utc-offset', type=float)
    p.add_argument('--search', type=float, default=150, help='largest clock error to look for with a strap, in minutes')
    p.add_argument('--nights', type=int, default=7, help='how many of the newest nights to use')
    p.add_argument('--save', action='store_true', help='write the result to the settings file')
    p = add('calibrate', cmd_calibrate, 'Learn the positions from a short chest-strap test.')
    p.add_argument('file')
    p.add_argument('--order', default='back,left,right,stomach', help='positions in the order in which they were held')
    p = add('oximeter', cmd_oximeter, 'Oxygen report from an oximeter CSV file.')
    p.add_argument('csv')
    p.add_argument('--time-format', help='Python strptime format of the time column')
    p.add_argument('--date', help='date of the first reading (yyyy-mm-dd), if the file has only clock times')
    p.add_argument('--offset', type=float)
    p.add_argument('--skip', type=float)
    p.add_argument('--no-cpap', action='store_true', help='do not pair with CPAP events')
    args = ap.parse_args(argv)
    try:
        args.fn(args)
    except C.CpapError as e:
        sys.exit(f'ERROR: {e}')
    except OSError as e:
        sys.exit(f'ERROR: {e.strerror or e}: {e.filename or ""}')
    except Exception as e:                           # a bug or very unusual input: one clear line instead of a traceback
        if args.debug:
            raise
        sys.exit(f'ERROR: unexpected problem in "{args.cmd}" ({type(e).__name__}: {e}). Use --debug for details.')


if __name__ == '__main__':
    main()
