"""Create ARTIFICIAL data for a demonstration and for the tests. Nothing in it comes from a real person.

  python make_demo_data.py FOLDER

Makes a ResMed-like card, watch files, chest-strap files, an oximeter file, a weight file, an OSCAR export and an Apple
Health export. truth.json lists what the analysis must find: the CPAP clock is 38 minutes ahead of real time, and so on.
"""
import csv
import datetime as dt
import json
import os
import sys
import zipfile

import numpy as np

OFFSET_MIN = 38                                  # the CPAP clock is this far ahead of real time
LAST = dt.date(2025, 3, 20)                      # the newest night; no clock change near it
CHANGE = LAST - dt.timedelta(days=20)            # first day with the new settings
FS = 25
HOURS = 6.0
# (minutes after mask-on, seconds, text, moving) - the pause ENDS at this time
EVENTS = [(12, 11, 'Obstructive Apnea', False), (65, 12, 'Obstructive Apnea', True), (100, 14, 'Obstructive Apnea', False),
          (131, 10, 'Central Apnea', False), (170, 12, 'Obstructive Apnea', True), (205, 13, 'Obstructive Apnea', False), (300, 0, 'Hypopnea', False)]
# (from minute, to minute, X, Y, Z in mG): left, back, right, stomach
POSITIONS = [(0, 65, -100, 980, 100, 'left'), (65, 170, -120, -60, 985, 'back'), (170, 260, -150, -970, -120, 'right'), (260, 360, -200, -80, -970, 'stomach')]
STAGES = [(0, 8, 'Awake'), (8, 60, 'Core'), (60, 90, 'Deep'), (90, 110, 'REM'), (110, 160, 'Core'), (160, 200, 'REM'), (200, 290, 'Core'), (290, 330, 'REM'), (330, 360, 'Core')]


def write_edf(path, start, recdur, sigs, ann=None):
    """sigs: list of (label, dimension, samples per record, values, scale). ann: list of (onset, duration, text)."""
    f = lambda x, n: str(x)[:n].ljust(n).encode('latin-1')
    if ann is not None:
        tals = [b'+0\x14\x14\x00'] + [f'+{o:g}\x15{d:g}\x14{t}\x14\x00'.encode() for o, d, t in ann]
        spr = 40
        nrec = len(tals)
        blocks = [np.frombuffer(t.ljust(2 * spr, b'\0'), '<i2') for t in tals]
        head = [('EDF Annotations', '', -1, 1, -32768, 32767, spr)]
        data = np.stack(blocks)
    else:
        nrec = len(sigs[0][3]) // sigs[0][2]
        head = [(la, di, -32768 * sc, 32767 * sc, -32768, 32767, n) for la, di, n, _, sc in sigs]
        data = np.concatenate([np.clip(np.round(np.asarray(v[:nrec * n]) / sc), -32768, 32767).astype('<i2').reshape(nrec, n) for _, _, n, v, sc in sigs], 1)
    h = f('0', 8) + f('DEMO', 80) + f('DEMO', 80) + f(start.strftime('%d.%m.%y'), 8) + f(start.strftime('%H.%M.%S'), 8) + \
        f(256 * (len(head) + 1), 8) + f('EDF+C', 44) + f(nrec, 8) + f(recdur, 8) + f(len(head), 4)
    for w, k in ((16, 0), (80, None), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (80, None), (8, 6), (32, None)):
        h += b''.join(f('' if k is None else round(x[k], 5) if isinstance(x[k], float) else x[k], w) for x in head)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as fh:
        fh.write(h + data.tobytes())


def night(root, sleep, strap_dir, day, rng, strap):
    on = dt.datetime.combine(day, dt.time(22, 40)) + dt.timedelta(minutes=int(rng.integers(0, 40)))     # real time
    mach = on + dt.timedelta(minutes=OFFSET_MIN)
    n = int(HOURS * 3600 * FS)
    t = np.arange(n) / FS
    knots = np.arange(0, HOURS * 3600 + 601, 600)
    rate = np.interp(t, knots, np.clip(np.cumsum(rng.normal(0, 0.9, len(knots))) * 0.7 + 15.5, 12.5, 19))
    rate += np.interp(t, np.arange(0, HOURS * 3600 + 31, 30), rng.normal(0, 0.5, int(HOURS * 120) + 2))
    phase = 2 * np.pi * np.cumsum(rate / 60) / FS
    amp = np.ones(n)
    for m, d, _, _ in EVENTS:
        if d:
            amp[int((m * 60 - d) * FS):int(m * 60 * FS)] = 0.03
            amp[int(m * 60 * FS):int((m * 60 + 8) * FS)] = 1.6
    flow = 0.5 * np.sin(phase) * amp + rng.normal(0, 0.01, n)
    folder = os.path.join(root, 'DATALOG', day.strftime('%Y%m%d'))
    stamp = mach.strftime('%Y%m%d_%H%M%S')
    rec = 60 * FS
    write_edf(os.path.join(folder, stamp + '_BRP.edf'), mach, 60, [('Flow.40ms', 'L/s', rec, flow, 0.002), ('Press.40ms', 'cmH2O', rec, np.full(n, 9.0), 0.02)])
    k = np.arange(0, n, 2 * FS)
    epap = 7 + 2.5 * np.exp(-((t[k] / 60 - 185) / 60) ** 2)
    leak = np.where((t[k] > 14400) & (t[k] < 15000), 0.5, 0.05) + rng.normal(0, 0.005, len(k)).clip(0)
    sig = [('Press.2s', 'cmH2O', epap + 1, 0.02), ('EprPress.2s', 'cmH2O', epap, 0.02), ('Leak.2s', 'L/s', leak, 0.02), ('RespRate.2s', 'bpm', rate[k], 0.2),
           ('MinVent.2s', 'L/min', 7 * amp[k], 0.125), ('Snore.2s', '', 0 * leak, 0.02), ('FlowLim.2s', '', 0 * leak, 0.01)]
    write_edf(os.path.join(folder, stamp + '_PLD.edf'), mach, 60, [(a, b, 30, v, s) for a, b, v, s in sig])
    write_edf(os.path.join(folder, stamp + '_EVE.edf'), mach, 0, None, [(0, 0, 'Recording starts')] + [(m * 60, d, x) for m, d, x, _ in EVENTS])
    # A session cut off by a power loss: a header with record count -1 and no data
    cut = mach - dt.timedelta(minutes=2)
    p = os.path.join(folder, cut.strftime('%Y%m%d_%H%M%S') + '_PLD.edf')
    write_edf(p, cut, 60, [('Press.2s', 'cmH2O', 30, np.zeros(30), 0.02)])
    with open(p, 'rb') as f:
        raw = f.read()
    with open(p, 'wb') as f:
        f.write(raw[:236] + b'-1      ' + raw[244:512])

    at = lambda m: (on + dt.timedelta(minutes=m)).replace(microsecond=0)
    rr = [[at(m).isoformat(), round(float(np.mean(rate[int(max(0, m * 60 - 90) * FS):int((m * 60 + 90) * FS)])) * 2 + rng.normal(0, 0.3)) / 2] for m in range(10, 355, 9)]
    with open(os.path.join(sleep, f'sleep_{day}.json'), 'w') as f:
        json.dump({'schema': 'sleep-night/1', 'night': day.isoformat(), 'device': 'Demo watch', 'stages': [[at(a).isoformat(), at(b).isoformat(), s] for a, b, s in STAGES], 'respiratory_rate': rr}, f, indent=1)
    if not strap:
        return on
    # Chest strap at 50 Hz (100 Hz ECG would be large; beats are simulated at 130 Hz in a second, short file)
    fs = 50
    ts = np.arange(int(HOURS * 3600 * fs)) / fs
    g = np.zeros((len(ts), 3))
    for a, b, x, y, z, _ in POSITIONS:
        g[(ts >= a * 60) & (ts < b * 60)] = (x, y, z)
    g += 12 * (-np.cos(np.interp(ts, t, phase)) * np.interp(ts, t, amp))[:, None] * np.array([0.3, 0.5, 0.8])
    g += rng.normal(0, 3, g.shape)
    for m, d, _, moving in EVENTS:
        if moving:
            i = (ts >= m * 60 - d + 1) & (ts < m * 60 + 2)
            g[i] += np.cumsum(rng.normal(0, 60, (i.sum(), 3)), 0) * np.hanning(i.sum())[:, None]
    utc0 = (on - dt.datetime(2000, 1, 1)).total_seconds()         # written with UTC offset 0; use --utc-offset 0
    ns = ((utc0 + ts) * 1e9).astype('int64')
    np.savetxt(os.path.join(strap_dir, 'strap_acc.csv'), np.column_stack([ns, g.round().astype(int)]), '%d', ',', header='Timestamp,X,Y,Z', comments='')
    q = (ts >= 200 * 60) & (ts < 210 * 60)
    te = np.arange(200 * 60, 210 * 60, 1 / 130)
    beats = np.arange(200 * 60, 210 * 60, 60 / 62)
    ecg = np.zeros(len(te))
    for b in beats:
        ecg += 1000 * np.exp(-((te - b) / 0.012) ** 2) * (np.abs(te - b) < 0.1)
    acc = np.stack([np.interp(te, ts[q], g[q, j]) for j in range(3)], 1).round()
    np.savetxt(os.path.join(strap_dir, 'strap_ecg.csv'), np.column_stack([((utc0 + te) * 1e9).astype('int64'), ecg.round(), acc]).astype('int64'), '%d', ',', header='Timestamp,ECG,X,Y,Z', comments='')
    return on


def main(out):
    rng = np.random.default_rng(7)
    root, sleep, strap = (os.path.join(out, x) for x in ('card', 'sleep', 'strap'))
    for d in (root, sleep, strap):
        os.makedirs(d, exist_ok=True)
    with open(os.path.join(root, 'Identification.tgt'), 'w') as f:
        f.write('#IMF 0001\n#SRN 00000000000\n#PNA AirSense_10_AutoSet\n')
    on = None
    for i in range(3, -1, -1):
        on = night(root, sleep, strap, LAST - dt.timedelta(days=i), rng, i == 0)

    # 80 daily summaries with a settings change 20 days before the last night
    nd = 80
    first = LAST - dt.timedelta(days=nd - 1)
    new = np.array([first + dt.timedelta(days=i) >= CHANGE for i in range(nd)])
    ahi = np.where(new, rng.normal(2.0, 0.5, nd), rng.normal(5.0, 1.0, nd)).clip(0.2)
    dur = np.where(np.arange(nd) % 17 == 5, 0, rng.normal(400, 30, nd))
    dur[-4:], ahi[-4:] = HOURS * 60, len(EVENTS) / HOURS          # the four nights with detailed files
    ahi[dur == 0] = -0.1
    s = lambda la, di, v, sc: (la, di, 1, np.broadcast_to(v, nd).astype(float), sc)
    write_edf(os.path.join(root, 'STR.edf'), dt.datetime.combine(first, dt.time(12)), 86400, [
        s('Duration', 'min.', dur, 1.0), s('Mode', '', 1, 1.0), s('S.AS.MaxPress', 'cmH2O', np.where(new, 16, 20), 0.02), s('S.AS.MinPress', 'cmH2O', np.where(new, 7, 4), 0.02),
        s('S.EPR.EPREnable', '', 1, 1.0), s('S.EPR.Level', 'cmH2O', np.where(new, 1, 3), 0.02), s('S.C.Press', 'cmH2O', 8, 0.02), s('Leak.50', 'L/s', 0.02, 0.02), s('Leak.95', 'L/s', 0.2, 0.02),
        s('AHI', '', ahi, 0.1), s('OAI', '', ahi * 0.6, 0.1), s('CAI', '', ahi * 0.3, 0.1), s('HI', '', ahi * 0.1, 0.1), s('UAI', '', 0, 0.1)])

    # Calibration: 30 s each on the back, left, right, stomach
    fs, parts = 50, []
    for v in ((-120, -60, 985), (-100, 980, 100), (-150, -970, -120), (-200, -80, -970)):
        parts += [np.tile(v, (30 * fs, 1)) + rng.normal(0, 4, (30 * fs, 3)), rng.normal(0, 600, (2 * fs, 3))]
    c = np.concatenate(parts).round().astype('int64')
    ns = ((on - dt.datetime(2000, 1, 1)).total_seconds() * 1e9 + np.arange(len(c)) * 2e7).astype('int64')
    np.savetxt(os.path.join(strap, 'calibration.csv'), np.column_stack([ns, c]), '%d', ',', header='Timestamp,X,Y,Z', comments='')

    # Oximeter: 4-second readings with two drops of about 6% after the events at 100 and 205 minutes
    with open(os.path.join(out, 'oximeter.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['Time', 'Oxygen Level', 'Pulse Rate', 'Motion'])
        for sec in range(0, int(HOURS * 3600), 4):
            v = 96 - sum(6 * np.exp(-((sec - m * 60 - 15) / 10) ** 2) for m in (100, 205))
            w.writerow([(on + dt.timedelta(seconds=sec)).strftime('%H:%M:%S %b %d %Y'), int(round(v)), 60 + sec % 3, 0])
    days = [LAST - dt.timedelta(days=i) for i in range(60, -1, -5)]
    with open(os.path.join(out, 'body_weight.json'), 'w') as f:
        json.dump({'weight': [{'date': f'{d}T07:00:00', 'value': round(70 + 0.3 * i, 1), 'unit': 'kg'} for i, d in enumerate(days)]}, f, indent=1)
    with open(os.path.join(out, 'oscar_summary.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['Date', 'Session Count', 'Start', 'End', 'Total Time', 'AHI', 'CA Count', 'A Count', 'OA Count', 'H Count'])
        for i in range(40):
            d = LAST - dt.timedelta(days=39 - i)
            n = 30 if i < 20 else 12
            w.writerow([d, 1, f'{d}T23:00:00', f'{d + dt.timedelta(days=1)}T05:00:00', '06:00:00', f'{n / 6 + (i % 3 - 1) * 0.2:.3f}', n // 3, 0, n // 2, n - n // 3 - n // 2])

    # A small Apple Health export with two sources for the same night
    z = lambda t: t.strftime('%Y-%m-%d %H:%M:%S +0000')
    at = lambda m: on + dt.timedelta(minutes=m)
    nm = {'Awake': 'Awake', 'Core': 'AsleepCore', 'Deep': 'AsleepDeep', 'REM': 'AsleepREM'}
    r = [f'<Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="Demo Watch" startDate="{z(at(a))}" endDate="{z(at(b))}" value="HKCategoryValueSleepAnalysis{nm[s]}"/>' for a, b, s in STAGES]
    r.append(f'<Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="Phone app" startDate="{z(at(-30))}" endDate="{z(at(400))}" value="HKCategoryValueSleepAnalysisInBed"/>')
    r.append(f'<Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="Phone app" startDate="{z(at(-20))}" endDate="{z(at(390))}" value="HKCategoryValueSleepAnalysisAsleepUnspecified"/>')
    r += [f'<Record type="HKQuantityTypeIdentifierRespiratoryRate" sourceName="Demo Watch" unit="count/min" startDate="{z(at(m))}" endDate="{z(at(m))}" value="15.5"/>' for m in range(10, 350, 20)]
    r.append(f'<Record type="HKQuantityTypeIdentifierBodyMass" sourceName="Demo Scale" unit="kg" startDate="{z(at(600))}" endDate="{z(at(600))}" value="71.8"/>')
    with zipfile.ZipFile(os.path.join(out, 'apple_export.zip'), 'w', zipfile.ZIP_DEFLATED) as f:
        f.writestr('apple_health_export/export.xml', '<?xml version="1.0" encoding="UTF-8"?>\n<HealthData locale="en_US">\n' + '\n'.join(r) + '\n</HealthData>\n')
    with open(os.path.join(out, 'truth.json'), 'w') as f:
        json.dump({'clock_offset_min': OFFSET_MIN, 'last_night': LAST.isoformat(), 'mask_on_real_time': on.isoformat(), 'settings_change': CHANGE.isoformat(),
                   'events': [{'end_minute_after_mask_on': m, 'seconds': d, 'type': t, 'during_body_turn': mv} for m, d, t, mv in EVENTS],
                   'positions': [p[:2] + (p[5],) for p in POSITIONS], 'strap_utc_offset_hours': 0}, f, indent=1)
    print(f'Demo data written to {os.path.abspath(out)}. The chest-strap files and the Apple Health file need --utc-offset 0.')


if __name__ == '__main__':
    if len(sys.argv) != 2 or sys.argv[1].startswith('-'):
        sys.exit(__doc__)
    main(sys.argv[1])
