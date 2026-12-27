"""End-to-end tests on artificial data. Run:  python tests/test_skill.py   (needs numpy; about one minute)"""
import argparse
import contextlib
import datetime as dt
import gzip
import http.server
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), 'cpap-sleep-analysis', 'scripts')
sys.path.insert(0, SCRIPTS)
import cpap  # noqa: E402
import cpaplib as C  # noqa: E402
import make_demo_data as D  # noqa: E402

TMP = START = None
LAST = D.LAST.strftime('%Y%m%d')


def script(name, *args):
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, name), *map(str, args)], capture_output=True, text=True, encoding='utf-8', cwd=TMP)
    if 'Traceback' in r.stderr:
        raise AssertionError(f'{name} {args} crashed:\n{r.stderr}')
    return r.returncode, r.stdout + r.stderr


def run(*args, fails=False):
    """Run cpap.py in this process. An unexpected exception fails the test because of --debug."""
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            cpap.main([*map(str, args), '--debug'])
    except SystemExit as e:
        if fails and str(e).startswith('ERROR'):
            return str(e)
        raise AssertionError(f'{args}: {e}\n{buf.getvalue()}')
    if fails:
        raise AssertionError(f'{args} should fail:\n{buf.getvalue()}')
    return buf.getvalue()


def write(name, data):
    os.makedirs(os.path.dirname(name) or '.', exist_ok=True)
    with open(name, 'w', encoding='utf-8') as f:
        f.write(data if isinstance(data, str) else json.dumps(data))
    return name


def read(name, mode='rb'):
    with open(name, mode) as f:
        return f.read()


def put(name, data):
    with open(name, 'wb') as f:
        f.write(data)


def copy_card(name):
    shutil.rmtree(name, ignore_errors=True)
    shutil.copytree('demo/card', name)
    return name


def cut_summary(source, target, first, count, shift=0):
    """Write some days of a summary file as a new file; `shift` moves the dates."""
    raw = read(source)
    nrec, hdr = int(raw[236:244]), int(raw[184:192])
    width = (len(raw) - hdr) // nrec
    start = dt.datetime.strptime(raw[168:176].decode(), '%d.%m.%y') + dt.timedelta(days=first + shift)
    put(target, raw[:168] + start.strftime('%d.%m.%y').encode() + raw[176:236] + str(count).ljust(8).encode() + raw[244:hdr] + raw[hdr + first * width:hdr + (first + count) * width])


def one(kind, card):
    return max(C.night_files(card, LAST, kind), key=os.path.getsize)


def setUpModule():
    global TMP, START
    START = os.getcwd()
    TMP = tempfile.mkdtemp(prefix='cpap [demo] \u00e4 ')         # brackets, a space and a special letter on purpose
    os.chdir(TMP)
    with contextlib.redirect_stdout(io.StringIO()):
        D.main('demo')
    run('init', '--archive', 'archive', '--sleep-dir', 'demo/sleep')
    run('import', 'demo/card')


def tearDownModule():
    os.chdir(START)
    shutil.rmtree(TMP, ignore_errors=True)


class Reports(unittest.TestCase):
    def test_detect(self):
        t = run('detect')
        self.assertIn('AirSense 10 AutoSet', t)
        self.assertIn('AutoSet (automatic CPAP): MaxPress 16, MinPress 7', t)
        self.assertNotIn('00000000000', t)               # the serial number stays masked

    def test_night_corrects_the_clock_and_skips_30_minutes(self):
        t = run('night')
        self.assertRegex(t, r'CPAP clock - 3[789]\.\d min; corrected with the watch breathing rate')
        self.assertRegex(t, r'whole night 6\.0 h:\s+OA 5 .*CA 1 .*H 1 ')
        self.assertRegex(t, r'after the first 30 min of each mask-on, 5\.5 h:\s+OA 4 ')
        self.assertIn('1 damaged or empty files skipped', t)
        self.assertRegex(t, r'REM\s+100 min\s+OA 2 ')
        self.assertNotIn('WARNING', t)

    def test_skip_can_be_switched_off(self):
        self.assertRegex(run('night', '--skip', 0), r'after the first 0 min of each mask-on, 6\.0 h:\s+OA 5 ')

    def test_night_with_strap(self):
        t = run('night', '--strap', 'demo/strap/strap_acc.csv', 'demo/strap/strap_ecg.csv', '--utc-offset', 0)
        self.assertIn('corrected with the chest strap', t)
        self.assertRegex(t, r'apneas: 2 during a body turn, 3 without movement')
        self.assertRegex(t, r'back\s+105 min')
        self.assertRegex(t, r'heart rate [+-]0')

    def test_date_after_the_strap_files(self):
        self.assertIn('2025-03-20', run('night', '--utc-offset', 0, '--strap', 'demo/strap/strap_acc.csv', '2025-03-20'))

    def test_strap_that_does_not_match_gives_no_turns(self):
        rows = read('demo/strap/strap_acc.csv', 'r').splitlines()
        body = [r.split(',', 1) for r in rows[1:]]
        write('wrong.csv', '\n'.join([rows[0]] + [f'{a[0]},{b[1]}' for a, b in zip(body, reversed(body))]))     # the night backwards
        t = run('night', '--strap', 'wrong.csv', '--utc-offset', 0)
        self.assertIn('body turns at the events are not reported', t)
        self.assertNotIn('during a body turn', t)
        self.assertRegex(t, r'(?m)^  back .* min$')                   # minutes only, no event rates

    def test_strap_for_a_part_of_the_night(self):
        rows = read('demo/strap/strap_acc.csv', 'r').splitlines()
        write('part.csv', '\n'.join(rows[:1 + 133 * 60 * 50]))
        self.assertIn('corrected with the chest strap', run('night', '--strap', 'part.csv', '--utc-offset', 0))

    def test_trend(self):
        t = run('trend', '--weight', 'demo/body_weight.json', '--monthly')
        self.assertIn('likely a real difference', t)
        self.assertRegex(t, r'(?m)^all\s+75 nights .* OA \d+\.\d\d  CA \d+\.\d\d  H \d+\.\d\d ')
        self.assertIn('rank correlation', t)

    def test_sleep(self):
        self.assertIn('(4 nights)', run('sleep'))

    def test_chart(self):
        try:
            import matplotlib  # noqa: F401
        except ImportError:
            self.skipTest('matplotlib is not installed')
        run('night', '--plot', 'n.png')
        self.assertGreater(os.path.getsize('n.png'), 10000)


class Clocks(unittest.TestCase):
    def test_from_watch(self):
        self.assertRegex(run('clock'), r'nights that agree: CPAP clock = real time \+3[789] min')

    def test_from_strap(self):
        t = run('clock', '2025-03-20', '--strap', 'demo/strap/strap_acc.csv', '--utc-offset', 0)
        self.assertLess(abs(float(re.search(r'real time ([+-][\d.]+) min \(chest', t).group(1)) - 38), 0.05, t)

    def test_other_nights_do_not_match(self):
        files = C.find_watch_files('demo/sleep')
        for a in files:
            n = C.Night('archive', a, 0, 0)
            for b, f in files.items():
                w = C.Watch(f)
                w.rr = [(t + dt.timedelta(days=(cpap.as_date(a) - cpap.as_date(b)).days), v) for t, v in w.rr]
                fit = C.fit_clock_breathing(n, w)
                if a == b and fit['clear']:
                    self.assertLessEqual(abs(fit['offset'] - 38), 2, a)
                elif a != b:
                    self.assertFalse(fit and fit['clear'], (a, b, fit))

    def test_stored_value_wins_over_a_small_difference(self):
        t = run('night', '--config', self.config(50))
        self.assertIn('CPAP clock - 50.0 min; stored', t)
        self.assertIn('WARNING: The watch suggests', t)

    def test_clock_change_is_found(self):
        t = run('night', '--config', self.config(-22))
        self.assertRegex(t, r'CPAP clock - 3[789]\.0 min; corrected')
        self.assertIn('summer or winter time', t)

    @staticmethod
    def fake(offsets):
        """A Clock with known matches. offsets: one value per night from 1 March 2025; None = no clear match."""
        nights = [f'202503{i + 1:02d}' for i in range(len(offsets))]
        c = cpap.Clock('', {'clock_offset_min': None}, argparse.Namespace(offset=None), dict.fromkeys(nights))
        c.fits = {n: o is not None and {'offset': o, 'clear': True, 'r': 0.9, 'n': 30} for n, o in zip(nights, offsets)}
        return c, nights

    def test_clock_set_by_the_user_in_the_middle(self):
        want = [-60, -60, -60, 0, 0, 0, 0, 0]
        c, nights = self.fake(want)
        self.assertEqual([c.get(n)[0] for n in nights], want)
        c, nights = self.fake([-60, 0, 0, 0])                         # one night only: a whole hour is a real change
        off, _, warn = c.get(nights[0])
        self.assertEqual((off, len(warn)), (-60, 1))
        c, nights = self.fake([38, 38, 77, 38])                       # one night with a value that makes no sense
        off, _, warn = c.get(nights[2])
        self.assertEqual((off, len(warn)), (38, 1))
        c, nights = self.fake([-60, -60, None, 0, 0])
        self.assertTrue(c.get(nights[2])[2])                          # uncertain, so there is a warning

    @staticmethod
    def config(offset):
        return write(f'c{offset}.json', {'archive': 'archive', 'sleep_dir': 'demo/sleep', 'clock_offset_min': offset})

    def test_zone_in_time_stamps_is_converted(self):
        self.assertEqual(C.parse_iso('2025-01-31T23:10:00Z', -5), dt.datetime(2025, 1, 31, 18, 10))
        self.assertEqual(C.parse_iso('2025-01-31 23:10:00 -0500', 1), dt.datetime(2025, 2, 1, 5, 10))
        self.assertEqual(C.parse_iso('2025-01-31T23:10'), dt.datetime(2025, 1, 31, 23, 10))

    def test_clock_time_formats(self):
        w = C.Watch(write('w/sleep_x.json', {'night': '2025-01-31 to 2025-02-01', 'stages': [['10:46 PM', '11:30 PM', 'light'], ['23:30', '6:05', 'rem']]}))
        self.assertEqual(w.stages[-1][1], dt.datetime(2025, 2, 1, 6, 5))
        self.assertEqual(w.night, '20250131')


class DamagedData(unittest.TestCase):
    def test_missing_event_file_is_not_zero_apneas(self):
        card = copy_card('noeve')
        os.remove(one('EVE', card))
        t = run('night', '--archive', card)
        self.assertIn('NOT known', t)
        self.assertNotRegex(t, r'OA \d')

    def test_damaged_event_file_of_a_short_session_is_harmless(self):
        card = copy_card('shorteve')
        short = min(C.night_files(card, LAST, 'PLD'), key=os.path.getsize)
        put(short.replace('PLD', 'EVE'), read(one('EVE', card))[:512])
        self.assertNotIn('WARNING', run('night', '--archive', card))
        put(one('EVE', card), b'')                                    # the event file of the long session
        self.assertIn('WARNING', run('night', '--archive', card))

    def test_missing_event_file_of_one_session(self):
        card = copy_card('noeve2')
        os.remove(card + '/STR.edf')
        start = dt.datetime.combine(D.LAST, dt.time(12)) + dt.timedelta(hours=20)
        D.write_edf(f'{card}/DATALOG/{LAST}/{start:%Y%m%d_%H%M%S}_PLD.edf', start, 60, [('Press.2s', 'cmH2O', 30, [9.0] * 30 * 60, 0.02)])
        self.assertIn('no event file for the session', run('night', '--archive', card))

    def test_cut_file_gives_a_warning(self):
        card = copy_card('cutpld')
        f = one('PLD', card)
        raw = read(f)
        put(f, raw[:len(raw) // 2])
        self.assertIn('Incomplete files', run('night', '--archive', card))

    def test_sleep_across_noon_stays_complete(self):
        start = dt.datetime(2025, 3, 11, 8, 0)
        name = 'noon/DATALOG/20250310/20250311_080000_'
        D.write_edf(name + 'PLD.edf', start, 60, [('Press.2s', 'cmH2O', 30, [9.0] * 30 * 420, 0.02)])
        D.write_edf(name + 'EVE.edf', start, 0, None, [(h * 1800, 12, 'Obstructive Apnea') for h in range(1, 13)])
        self.assertRegex(run('night', '2025-03-10', '--archive', 'noon', '--skip', 0), r'whole night 7\.0 h:\s+OA 12 \(1\.71/h\)')

    def test_oscar_backup_layout(self):
        os.makedirs('backup/DATALOG/2025')
        for k in ('PLD', 'EVE', 'BRP'):
            for f in C.night_files('demo/card', LAST, k):
                with gzip.open(os.path.join('backup/DATALOG/2025', os.path.basename(f) + '.gz'), 'wb') as g:
                    g.write(read(f))
        shutil.copy('demo/card/STR.edf', 'backup')
        self.assertRegex(run('night', '--archive', 'backup', '--offset', 38), r'whole night 6\.0 h:\s+OA 5 ')

    def test_older_card_does_not_replace_the_summary(self):
        run('init', '--config', 'old.json', '--archive', 'oldarch')
        run('import', 'demo/card', '--config', 'old.json')
        card = copy_card('oldcard')
        cut_summary('demo/card/STR.edf', card + '/STR.edf', 0, 30)
        self.assertIn('older STR.edf', run('import', card, '--config', 'old.json'))
        self.assertEqual(max(C.read_str('oldarch')), D.LAST)

    def test_formatted_card_loses_no_days(self):
        run('init', '--config', 'fmt.json', '--archive', 'fmtarch')
        run('import', 'demo/card', '--config', 'fmt.json')
        os.makedirs('fmtarch/STR_Backup')
        cut_summary('fmtarch/STR.edf', 'fmtarch/STR_Backup/STR-20250302.edf', 0, 62)
        card = copy_card('fmtcard')
        cut_summary('fmtarch/STR.edf', card + '/STR.edf', 79, 1, 1)
        before = set(C.read_str('fmtarch'))
        run('import', card, '--config', 'fmt.json')
        self.assertEqual(set(C.read_str('fmtarch')), before | {D.LAST + dt.timedelta(days=1)})

    def test_import_twice_copies_only_the_summary(self):
        self.assertRegex(run('import', 'demo/card'), r'Copied 1 new')

    def test_series_11_modes(self):
        card = copy_card('as11')
        os.remove(card + '/Identification.tgt')
        write(card + '/Identification.json', {'FlowGenerator': {'IdentificationProfiles': {'Product': {'ProductName': 'AirSense 11 AutoSet', 'SerialNumber': '12345678901'}}}})
        self.assertIn('AutoSet (automatic CPAP)', run('detect', card))
        self.assertEqual(C.MODES_11[3], 0)


class OtherFiles(unittest.TestCase):
    def test_calibration(self):
        t = run('calibrate', 'demo/strap/calibration.csv', '--config', 'other.json')
        self.assertIn("'lateral': 'Y', 'left_sign': 1, 'front': 'Z', 'back_sign': 1, 'vertical': 'X'", t)
        self.assertIn('Found 4 steady positions', run('calibrate', 'demo/strap/calibration.csv', '--order', 'back,left', '--config', 'other.json', fails=True))
        self.assertIn('separate recording', run('calibrate', 'demo/strap/strap_acc.csv', '--config', 'other.json', fails=True))

    def test_phone_time_of_android_files(self):
        import strap
        rows = ['Phone timestamp;sensor timestamp [ns];X [mg];Y [mg];Z [mg]'] + \
            [f'2025-03-20T23:00:{i // 50:02d}.{i % 50 * 20:03d};{599616000000000000 + i * 20000000};0;0;{1000 + i % 3}' for i in range(500)]
        d = strap.load_csv(write('psl.csv', '\n'.join(rows) + '\n2025-03-20T23:00:10.000;5996'))
        self.assertEqual(d['start'], dt.datetime(2025, 3, 20, 23, 0))
        self.assertAlmostEqual(d['rel'][-1], 9.98, 2)

    def test_oximeter(self):
        t = run('oximeter', 'demo/oximeter.csv')
        self.assertRegex(t, r'drops of 3% or more: 2 ')
        self.assertIn('2 had a drop of 3% or more', t)               # the watch corrects the clock here too

    def test_oximeter_formats(self):
        rows = [f'{(22 * 60 + 50 + i) // 60 % 24:02d}:{(50 + i) % 60:02d}:00,{95 + i % 2}%,60' for i in range(120)]
        write('ox.csv', 'Time,SpO2(%),Pulse\n' + '\n'.join(rows))
        self.assertIn('--date', run('oximeter', 'ox.csv', '--no-cpap', fails=True))
        self.assertIn('2025-01-31 22:50 to 00:49: 2.0 h', run('oximeter', 'ox.csv', '--no-cpap', '--date', '2025-01-31'))
        self.assertIn('22:50 to 00:49: 2.0 h', run('oximeter', 'ox.csv', '--no-cpap', '--date', '2025-01-31', '--time-format', '%H:%M:%S'))
        slow = [f'2025-01-31 {22 + i // 60:02d}:{i % 60:02d},95' for i in range(100) for _ in range(15) if not 30 <= i < 60]
        self.assertIn('1.2 h of valid data, one reading every 4 s', run('oximeter', write('ox3.csv', 'Time,SpO2\n' + '\n'.join(slow)), '--no-cpap'))
        write('ox2.csv', 'Date,Time,SpO2\n' + '\n'.join(f'03/04/2025,{r[:8]},95' for r in rows[:70]))
        self.assertIn('can be read as 2025-03-04 or 2025-04-03', run('oximeter', 'ox2.csv', '--no-cpap', fails=True))

    def test_weight_files(self):
        w, u = cpap.read_weight(write('w1.csv', 'Date;Target weight;Weight (kg)\n25.01.2025;70;82,4\n26.01.2025;70;82,0\n'))
        self.assertEqual((w[dt.date(2025, 1, 25)], u), (82.4, 'kg'))
        w, u = cpap.read_weight(write('w2.json', {'weight': [{'date': '2025-01-01', 'value': 180, 'unit': 'lb'}, {'date': '2025-01-02', 'value': 82, 'unit': 'kg'}]}))
        self.assertAlmostEqual(w[dt.date(2025, 1, 1)], 81.65, 1)
        w, u = cpap.read_weight(write('w4.csv', 'Date,Water mass (kg),Weight\n2025-01-31,41.2,82.4 kg (181.7 lb)\n'))
        self.assertEqual((w[dt.date(2025, 1, 31)], u), (82.4, 'kg'))
        for name, text in (('w5.csv', 'Date,Weight (kg/lb)\n2025-01-31,82\n'), ('w6.csv', 'Date,Weight\n25-01-31,82 kg\n'), ('w7.csv', 'Date,Weight\n2025-01-30,82 kg\n2025-01-31,180\n')):
            with self.assertRaises(C.CpapError, msg=name):
                cpap.read_weight(write(name, text))
        for bad in ('{"weight": null}', '{', '[1]', '{"weight": [{"date": "2025-13-45", "value": 80}]}'):
            with self.assertRaises(C.CpapError):
                cpap.read_weight(write('w3.json', bad))

    def test_oscar(self):
        t = run('oscar', 'demo/oscar_summary.csv', '--split', '2025-03-01')
        self.assertRegex(t, r'before 2025-03-01\s+20 nights\s+120\.0 h\s+AHI\s+4\.99')
        head = 'Date,Session Count,Start,End,Total Time,AHI,CA Count,A Count,OA Count,H Count,UA Count\n'
        t = run('oscar', write('o.csv', head + '2025-01-01,1,,,06:00:00,2.0,0,2,4,0,6\n'))
        self.assertIn('UA 1.33', t)
        self.assertIn('Daily', run('oscar', write('s.csv', 'Date,Session,Start,End,Total Time,AHI\n'), fails=True))

    def test_apple_health(self):
        code, t = script('apple_health.py', 'demo/apple_export.zip', '--out', 'apple', '--utc-offset', 0)
        self.assertEqual(code, 0, t)
        self.assertIn('1 nights from "Demo Watch"', t)
        j = json.loads(read('apple/sleep_2025-03-20.json'))
        self.assertEqual(j['summary_min']['REM'], 100.0)
        self.assertEqual(len(j['respiratory_rate']), 17)

    def test_apple_health_sleep_across_noon(self):
        r = ''.join(f'<Record type="HKCategoryTypeIdentifierSleepAnalysis" sourceName="Ann\u2019s Apple Watch" startDate="2025-03-11 {a}:00:00 +0000" endDate="2025-03-11 {b}:00:00 +0000" '
                    'value="HKCategoryValueSleepAnalysisAsleepCore"/>' for a, b in (('08', '11'), ('11', '13'), ('13', '15')))
        write('day.xml', '<HealthData>' + r + '</HealthData>')
        code, t = script('apple_health.py', 'day.xml', '--out', 'day', '--utc-offset', 0)
        self.assertEqual((code, os.listdir('day')), (0, ['sleep_2025-03-10.json']), t)
        nap = write('nap.xml', read('day.xml', 'r').replace('2025-03-11 13:00:00', '2025-03-11 17:00:00').replace('2025-03-11 15:00:00', '2025-03-11 23:00:00').replace('11 17:00:00 +0000" value', '11 13:00:00 +0000" value'))
        script('apple_health.py', nap, '--out', 'nap', '--utc-offset', 0)
        self.assertEqual(sorted(os.listdir('nap')), ['sleep_2025-03-10.json', 'sleep_2025-03-11.json'])
        self.assertNotIn('Ann', t + read('day/sleep_2025-03-10.json').decode())
        self.assertEqual(json.loads(read('day/sleep_2025-03-10.json'))['summary_min']['Core'], 420)

    def test_clear_errors(self):
        broken = write('b/sleep_bad.json', {'night': '2025-03-20', 'stages': [['25:99', None, 'REM']]})
        for args in (('night', '2001-01-01'), ('night', '2025-02-30'), ('night', 'yesterday'), ('detect', 'demo/sleep'), ('import', 'nowhere'), ('oscar', 'demo/oximeter.csv'),
                     ('night', '--watch', 'demo/truth.json'), ('night', '--watch', broken), ('night', '--plot', 'x.foo'), ('night', '--config', write('l.json', '[]')),
                     ('night', '--config', write('n.json', '{"archive": 5}')), ('night', '--strap', 'demo/oximeter.csv'), ('sleep', '--sleep-dir', 'b')):
            self.assertTrue(run(*args, fails=True).startswith('ERROR'), args)


class WifiCard(unittest.TestCase):
    """A small web server that answers like a FlashAir card."""

    def test_download(self):
        card = os.path.abspath('demo/card')

        class Card(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                p = self.path
                if 'op=108' in p:
                    body = b'F19BAW3AW2.00.02'
                elif 'op=100' in p:
                    d = p.split('DIR=')[1]
                    full = os.path.join(card, d.strip('/'))
                    lines = ['WLANSD_FILELIST']
                    for n in os.listdir(full):
                        f = os.path.join(full, n)
                        folder = os.path.isdir(f)
                        lines.append(f'{"" if d == "/" else d},{n},{0 if folder else os.path.getsize(f)},{16 if folder else 32},23156,24576')
                    body = '\r\n'.join(lines).encode()
                else:
                    body = read(os.path.join(card, p.strip('/')))
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        s = http.server.HTTPServer(('127.0.0.1', 0), Card)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        try:
            for files in (r'[1-9]\d+', '1', '1'):        # later runs download only STR.edf, also if the local copy is damaged
                code, t = script('flashair_sync.py', '--archive', 'wifi', '--host', f'127.0.0.1:{s.server_port}')
                self.assertEqual(code, 0, t)
                self.assertRegex(t, rf'OK: .* 4 nights on the card, {files} files downloaded')
                self.assertEqual(max(C.read_str('wifi')), D.LAST)
                if files == '1':
                    put('wifi/STR.edf', b'')
        finally:
            s.shutdown()
            s.server_close()
        self.assertRegex(run('night', '--archive', 'wifi', '--offset', 38), r'whole night 6\.0 h:\s+OA 5 ')


if __name__ == '__main__':
    unittest.main(verbosity=1)
