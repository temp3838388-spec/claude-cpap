"""Chest-strap support: sleep position, body movement, breathing-based clock alignment and heart rate from ECG.

Reads CSV files with a time stamp column and X, Y, Z acceleration, and optionally ECG (tested with Polar H10 exports).
"""
import re

import numpy as np

import cpaplib as C

FS = 25                         # samples per second on the internal grid
N = C.GRID_SEC * FS


def _numbers(path, delim, first, cols):
    try:
        return np.loadtxt(path, delimiter=delim, skiprows=first, usecols=cols, ndmin=2, encoding='utf-8-sig')
    except ValueError:                           # text columns, empty cells or a cut-off last line
        rows = []
        for r in C.read_rows(path, delim, first):
            try:
                rows.append([float(r[c]) for c in cols])
            except (ValueError, IndexError):
                continue
        return np.array(rows, float).reshape(-1, len(cols))


def load_csv(path, utc_offset_h=None):
    """Return dict(unix, xyz in mG or None, ecg or None). `unix` is seconds; local text times are handled as well."""
    delim, head, first = C.open_csv(path)
    low = [h.lower() for h in head]
    times = [i for i, h in enumerate(low) if 'time' in h]
    xyz = [next((i for i, h in enumerate(low) if re.match(rf'(acc[ _]?)?{a}\b', h)), None) for a in 'xyz']
    ecg = next((i for i, h in enumerate(low) if h.startswith('ecg')), None)
    if None in xyz and ecg is None:
        raise C.CpapError(f'{path}: no X, Y, Z or ECG columns. Header: {head}')
    data_cols = [c for c in xyz + [ecg] if c is not None]
    probe = next((r for r in C.read_rows(path, delim, first) if len(r) > max(times + data_cols)), None)
    if probe is None:
        raise C.CpapError(f'{path}: no data rows')
    numeric = [i for i in times if re.fullmatch(r'\s*\d{9,}(\.\d+)?\s*', probe[i])]
    if numeric:
        t_col = next((i for i in numeric if 'sensor' in low[i]), numeric[0])
        m = _numbers(path, delim, first, [t_col] + data_cols)
        if not len(m):
            raise C.CpapError(f'{path}: no numeric data rows')
        t0 = m[0, 0]
        div = 1e9 if t0 > 3e17 else 1e6 if t0 > 1e15 else 1e3 if t0 > 1e12 else 1
        unix = C.stamp_to_unix(t0) + (m[:, 0] - t0) / div
        vals = m[:, 1:]
        local0 = C.to_local(unix[0], utc_offset_h)
        # Some apps add the time of the phone. It is correct even if the clock of the sensor was never set.
        text = [i for i in times if i not in numeric and re.match(r'\s*\d{4}-\d{2}-\d{2}', probe[i])]
        if text:
            local0 = C.parse_iso(probe[text[0]], utc_offset_h)
    else:
        ts, vals = [], []
        for r in C.read_rows(path, delim, first):
            try:
                x = r[times[0]].strip().replace(' ', 'T')
                row = [float(r[c]) for c in data_cols]
                ts.append(np.datetime64(re.sub(r'(Z|[+-]\d{2}:?\d{2})$', '', x), 'ms'))
                vals.append(row)
            except (ValueError, IndexError):
                continue                         # an incomplete line
        if len(ts) < 10:
            raise C.CpapError(f'{path}: cannot read the time or data columns. First row: {probe}')
        ts, vals = np.array(ts), np.array(vals)
        unix = (ts - ts[0]) / np.timedelta64(1, 's')
        local0 = C.parse_iso(probe[times[0]], utc_offset_h)
    rel = unix - unix[0]
    if len(rel) < 10 or not rel[-1] > 0:
        raise C.CpapError(f'{path}: the time column does not advance')
    out = {'start': local0, 'rel': rel, 'xyz': None, 'ecg': None}
    k = 0
    if None not in xyz:
        a = vals[:, :3]
        k = 3
        g = np.nanmedian(np.linalg.norm(a, axis=1))
        if not g > 0:
            raise C.CpapError(f'{path}: the acceleration is zero')
        out['xyz'] = a * (1 if 700 < g < 1300 else 1000 / g)     # g, m/s2 or raw counts -> mG
    if ecg is not None:
        out['ecg'] = vals[:, k]
    return out


class Strap:
    """All strap files of one night on a 25 Hz grid in real time."""

    def __init__(self, paths, base, axes, utc_offset_h=None):
        self.base, self.axes = base, axes
        self.acc = np.full((N, 3), np.nan)
        self.beats, self.files = [], []
        for p in paths:
            d = load_csv(p, utc_offset_h)
            s0 = (d['start'] - base).total_seconds()
            sec = s0 + d['rel']
            if sec[-1] < 0 or sec[0] >= 26 * 3600:        # it must start before the noon that ends the night
                raise C.CpapError(f'{p}: recorded {d["start"]:%Y-%m-%d %H:%M}, which is not in the night of {base:%Y-%m-%d}')
            self.files.append((p, d['start'], d['rel'][-1], d['ecg'] is not None))
            if d['xyz'] is not None:
                i = np.floor(sec * FS).astype(int)
                ok = (i >= 0) & (i < N)
                n = np.bincount(i[ok], minlength=N)
                for j in range(3):
                    s = np.bincount(i[ok], weights=d['xyz'][ok, j], minlength=N)
                    self.acc[:, j] = np.where(n > 0, s / np.maximum(n, 1), self.acc[:, j])
            if d['ecg'] is not None:
                self.beats.append(r_peaks(sec, d['ecg']))
        self._fill_short_gaps()
        self.have = ~np.isnan(self.acc[:, 0])
        self.has_acc = bool(self.have.any())
        self._position()
        self._movement()
        self.hr = self._heart_rate()

    def _fill_short_gaps(self):
        """Close gaps shorter than 0.5 s that come from sampling below 25 Hz."""
        bad = np.isnan(self.acc[:, 0])
        if bad.all() or not bad.any():
            return
        idx = np.arange(N)
        good = idx[~bad]
        left = np.searchsorted(good, idx[bad], 'right') - 1
        inside = (left >= 0) & (left < len(good) - 1)
        b, l = idx[bad][inside], left[inside]
        near = good[l + 1] - good[l] <= FS // 2 + 1
        for j in range(3):
            self.acc[b[near], j] = np.interp(b[near], good, self.acc[good, j])

    @staticmethod
    def _smooth(x, w):
        ok = ~np.isnan(x)
        c, n = np.r_[0, np.cumsum(np.where(ok, x, 0))], np.r_[0, np.cumsum(ok)]
        i = np.arange(len(x))
        a, b = np.maximum(i - w // 2, 0), np.minimum(i + w // 2 + 1, len(x))
        return (c[b] - c[a]) / np.maximum(n[b] - n[a], 1)

    def _position(self):
        ax = {'X': 0, 'Y': 1, 'Z': 2}
        a = self.axes
        lat = self._smooth(self.acc[:, ax[a['lateral']]], 3 * FS) * a['left_sign']
        front = self._smooth(self.acc[:, ax[a['front']]], 3 * FS) * a['back_sign']
        vert = self._smooth(self.acc[:, ax[a['vertical']]], 3 * FS)
        self.roll = np.degrees(np.arctan2(lat, front))
        r = np.abs(self.roll)
        p = np.select([np.abs(vert) > 700, r <= 45, r >= 135, self.roll > 0], ['upright', 'back', 'stomach', 'left'], 'right').astype(object)
        p[~self.have] = ''
        self.pos = p

    def _movement(self):
        """Peak-to-peak acceleration within the last second (mG)."""
        a = self.acc
        hi, lo = a.copy(), a.copy()
        for s in range(1, FS):
            hi[s:] = np.fmax(hi[s:], a[:-s])
            lo[s:] = np.fmin(lo[s:], a[:-s])
        self.move = np.where(self.have, np.linalg.norm(hi - lo, axis=1), np.nan)

    def _heart_rate(self):
        hr = np.full(C.GRID_SEC, np.nan)
        for bt in self.beats:
            if len(bt) < 20:
                continue
            rr, mid = np.diff(bt), bt[1:]
            med = np.array([np.median(rr[max(0, i - 5):i + 6]) for i in range(len(rr))])
            ok = (rr > 0.33) & (rr < 2.0) & (np.abs(rr - med) < 0.25 * med)
            if ok.sum() < 20:
                continue
            t = np.arange(max(0, int(mid[ok][0]) + 1), min(C.GRID_SEC, int(mid[ok][-1])))
            v = np.interp(t, mid[ok], 60 / rr[ok])
            near = np.searchsorted(mid[ok], t)
            gap = mid[ok][np.minimum(near, ok.sum() - 1)] - mid[ok][np.maximum(near - 1, 0)]
            hr[t] = np.where(gap <= 5, v, np.nan)
        return hr

    def hr_rise(self, end_s):
        """Highest heart rate around the end of an event minus the usual rate before it."""
        i = int(end_s)
        if i < 60 or i + 20 > C.GRID_SEC:
            return float('nan')
        b, c = self.hr[i - 60:i - 15], self.hr[i - 2:i + 20]
        if np.isnan(b).mean() > 0.3 or np.isnan(c).mean() > 0.3:
            return float('nan')
        return float(np.nanmax(c) - np.nanmedian(b))

    def classify(self, end_s, dur):
        """Order of breathing pause and body movement for one apnea.

        'turn'    strong movement was already going on, or started within 5 s of the pause: probably a breath-hold
                  while turning, not a closed throat
        'late'    movement started later in the pause or within 10 s after it: an arousal that ended the apnea
        'still'   no strong movement
        None      no strap data
        """
        start = end_s - max(dur, 10)
        a, b = int((start - 60) * FS), int((start - 15) * FS)
        i0, i1, i2 = int((start - 8) * FS), int(end_s * FS), int((end_s + 10) * FS)
        if a < 0 or i2 > N:
            return None, float('nan')
        quiet, near = self.move[a:b], self.move[i0:i2]
        if np.isnan(quiet).mean() > 0.3 or np.isnan(near).mean() > 0.3:
            return None, float('nan')
        limit = max(60.0, 3 * float(np.nanpercentile(quiet, 90)))
        with np.errstate(invalid='ignore'):
            hit = np.where(near > limit)[0]
        if not len(hit):
            return 'still', float('nan')
        onset = hit[0] / FS - 8                  # seconds after the start of the pause
        during = np.any(hit + i0 < i1) and np.any(hit + i0 >= int(start * FS))
        return ('turn' if onset <= 5 and during else 'late'), onset


def r_peaks(sec, ecg):
    """Times of the heart beats in an ECG trace. Handles gaps by working on continuous pieces."""
    step = np.median(np.diff(sec))
    fs = 1 / step
    cuts = np.r_[0, np.where(np.diff(sec) > 5 * step)[0] + 1, len(sec)]
    out = []
    for a, b in zip(cuts[:-1], cuts[1:]):
        if b - a < 5 * fs:
            continue
        x = np.nan_to_num(ecg[a:b] - np.nanmedian(ecg[a:b]))
        f = np.fft.rfft(x)
        fr = np.fft.rfftfreq(len(x), step)
        f[(fr < 8) | (fr > 25)] = 0
        w = max(3, int(0.1 * fs))
        en = np.convolve(np.fft.irfft(f, len(x)) ** 2, np.ones(w) / w, 'same')
        block, peaks = int(10 * fs), []
        for i in range(0, len(en), block):
            seg = en[i:i + block]
            if len(seg) < fs:
                continue
            th = 0.35 * np.percentile(seg, 98)
            for k in np.where((seg > th) & (seg >= np.r_[0, seg[:-1]]) & (seg > np.r_[seg[1:], 0]))[0] + i:
                if peaks and k - peaks[-1] < 0.35 * fs:
                    if en[k] > en[peaks[-1]]:
                        peaks[-1] = k
                else:
                    peaks.append(k)
        out.append(sec[a:b][np.array(peaks, int)])
    return np.concatenate(out) if out else np.array([])


# ------------------------------------------------------------------ clock alignment
def _band(x, fs):
    f = np.fft.rfft(x - x.mean())
    fr = np.fft.rfftfreq(len(x), 1 / fs)
    f[(fr < 0.12) | (fr > 0.6)] = 0
    return np.fft.irfft(f, len(x))


def _down(x, k):
    m = x[:len(x) // k * k].reshape(-1, k)
    ok = ~np.isnan(m)
    n = ok.sum(1)
    return np.where(n > 0, np.where(ok, m, 0).sum(1) / np.maximum(n, 1), np.nan)


def align(night, strap, search_min=90, max_windows=24):
    """Match the chest movement of breathing with the CPAP airflow. `night` needs need_flow=True.

    Each window of 5 minutes gives a curve of similarity against the time shift. One window alone can be wrong by half a
    breath, but the mean of all curves has its peak at the common shift. Returns (extra_s, r, agreeing, tried): add
    extra_s to night times to get strap times. None if there is no common shift.
    """
    fs, W = 5, 300 * 5
    L = int(search_min * 60 * fs)
    flow = _down(night.flow, FS // fs)
    ok = ~np.isnan(flow)
    if ok.sum() < 3 * W:
        return None
    vol = _band(np.cumsum(np.where(ok, flow - np.nanmean(flow), 0)), fs)
    vol[~ok] = 0
    acc = np.stack([_down(strap.acc[:, j], FS // fs) for j in range(3)], 1)
    cand = []
    for i in range(0, len(vol) - W, W):
        a = acc[i:i + W]
        if np.isnan(a).any(1).mean() > 0.02:
            continue
        a = np.where(np.isnan(a), np.nanmean(a, 0), a)
        cand.append((np.linalg.norm(a.std(0)), i, a))
    cand = sorted(cand, key=lambda c: c[0])[:max_windows]    # the calmest windows give the cleanest breathing signal
    if len(cand) < 3:
        return None
    total, count, single = np.zeros(2 * L + 1), np.zeros(2 * L + 1), []
    floor = 0.05 * np.sqrt(W) * vol[ok].std()
    for _, i, a in cand:
        lo, hi = max(0, i - L), min(len(vol), i + W + L)
        seg = vol[lo:hi]
        y = np.linalg.svd(np.stack([_band(a[:, c], fs) for c in range(3)], 1), full_matrices=False)[0][:, 0]
        n = len(seg) + W
        num = np.fft.irfft(np.fft.rfft(seg, n) * np.conj(np.fft.rfft(y, n)), n)[:len(seg) - W + 1]
        e = np.r_[0, np.cumsum(seg ** 2)]
        en = np.sqrt(np.maximum(e[W:] - e[:-W], 0))
        r = np.where(en > floor, np.abs(num) / np.maximum(en, floor), 0)
        k0 = lo - i + L
        total[k0:k0 + len(r)] += r
        count[k0:k0 + len(r)] += en > floor
        single.append(int(r.argmax()) + k0)
    mean = np.where(count >= max(3, 0.6 * len(cand)), total / np.maximum(count, 1), 0)
    k = int(mean.argmax())
    away = np.abs(np.arange(len(mean)) - k) > 10 * fs
    agree = sum(abs(s - k) <= 3 * fs for s in single)
    # Regular breathing in a short recording also gives high side peaks. Then the agreement of the windows decides.
    distinct = mean[k] - mean[away].max(initial=0) >= 0.15
    if mean[k] < 0.5 or agree < max(3, 0.4 * len(cand)) or not (distinct or agree >= 0.7 * len(cand)):
        return None
    return -(k - L) / fs, float(mean[k]), int(agree), len(cand)


# ------------------------------------------------------------------ calibration of positions
def calibrate(path, order):
    """Find the axes from a recording in which the person lay in known positions, in the given order."""
    d = load_csv(path)
    if d['xyz'] is None:
        raise C.CpapError('The calibration file has no acceleration columns')
    if d['rel'][-1] > 1200:
        raise C.CpapError(f'This recording is {d["rel"][-1] / 60:.0f} minutes long. The calibration is a separate recording of a few minutes.')
    sec, a = np.floor(d['rel']).astype(int), d['xyz']
    segs = []
    for s in range(sec[-1] + 1):
        m = a[sec == s]
        if len(m) < 5 or np.linalg.norm(m.std(0)) > 60:
            continue
        v = m.mean(0)
        if segs:
            q = segs[-1]
            c = np.dot(v, q['sum']) / np.linalg.norm(v) / np.linalg.norm(q['sum'])
            if c > np.cos(np.radians(35)):
                q['sum'] = q['sum'] + v
                q['n'] += 1
                q['to'] = s
                continue
        segs.append({'sum': v.copy(), 'n': 1, 'from': s, 'to': s})
    segs = [q for q in segs if q['n'] >= 8]
    found = [(q['from'], q['to'], (q['sum'] / q['n']).round().astype(int).tolist()) for q in segs]
    if len(segs) != len(order):
        raise C.CpapError(f'Found {len(segs)} steady positions, but the order has {len(order)}: {order}.\n' +
                          '\n'.join(f'  {f}-{t} s  X Y Z = {v}' for f, t, v in found) +
                          '\nHold each position for 30 seconds, or give the order that matches this list.')
    mean = {}
    for name, (_, _, v) in zip(order, found):
        mean.setdefault(name, np.array(v, float))
    missing = {'back', 'left', 'right'} - set(mean)
    if missing:
        raise C.CpapError(f'The calibration needs back, left and right. Missing: {", ".join(sorted(missing))}')
    front = int(np.argmax(np.abs(mean['back'] - mean.get('stomach', 0 * mean['back']))))
    side = np.abs(mean['left'] - mean['right'])
    side[front] = -1
    lat = int(np.argmax(side))
    axes = {'lateral': 'XYZ'[lat], 'left_sign': 1 if mean['left'][lat] > mean['right'][lat] else -1,
            'front': 'XYZ'[front], 'back_sign': 1 if mean['back'][front] > 0 else -1,
            'vertical': 'XYZ'[3 - front - lat], 'calibrated': True}
    return axes, list(zip(order, found))
