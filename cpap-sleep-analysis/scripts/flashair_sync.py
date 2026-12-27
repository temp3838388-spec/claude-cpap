"""Optional: download new CPAP data over WiFi from a Toshiba FlashAir card (W-02, W-03 or W-04) into the archive.

  python flashair_sync.py --archive FOLDER                      find the card by name or by a scan of the home network
  python flashair_sync.py --archive FOLDER --host 192.168.1.50  use a known address or name

Uses only HTTP GET requests, so nothing changes on the card. Needs no extra packages. Made for a daily scheduled run:
exit code 0 = done, 1 = card not found (machine off or away), 2 = error. See references/wifi-card.md.
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import http.client
import os
import re
import shutil
import socket
import sys
import time
import urllib.parse
import urllib.request

RECHECK = 3                     # newest nights that are always checked again


def get(host, path, timeout=60):
    with urllib.request.urlopen(f'http://{host}{path}', timeout=timeout) as r:
        return r.read()


def is_flashair(host, timeout=8):
    """The firmware query is specific to FlashAir; all versions answer with a text such as F19BAW3AW2.00.02."""
    try:
        t = get(host, '/command.cgi?op=108', timeout).decode('ascii', 'replace').strip()
        return t if re.fullmatch(r'F[0-9A-Z]{6,}\.\d+\.\d+', t) else None
    except (OSError, ValueError, http.client.HTTPException):
        return None                              # another device, or one that does not speak HTTP


def scan():
    """Look for a FlashAir on the local /24 network."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('10.255.255.255', 1))         # no packet is sent; this only selects the local address
        ip = s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()
    net = ip.rsplit('.', 1)[0]

    def is_open(h):
        try:
            with socket.create_connection((h, 80), timeout=1.5):
                return h
        except OSError:
            return None
    with cf.ThreadPoolExecutor(64) as ex:
        hosts = [h for h in ex.map(is_open, (f'{net}.{i}' for i in range(1, 255))) if h]
    return next((h for h in hosts if is_flashair(h)), None)


def listing(host, folder):
    """Files in one card folder as (name, size, is_folder, time)."""
    res = []
    text = get(host, '/command.cgi?op=100&DIR=' + urllib.parse.quote(folder)).decode('utf-8', 'replace')
    for line in text.splitlines():
        p = line.rsplit(',', 4)                  # the folder column is EMPTY for the top folder of the card
        if len(p) != 5 or ',' not in p[0]:
            continue
        where, name = p[0].split(',', 1)
        if where not in (folder, '' if folder == '/' else folder):
            continue
        size, attr, d, t = (int(x) for x in p[1:])
        try:
            when = dt.datetime((d >> 9) + 1980, (d >> 5) & 15, d & 31, t >> 11, (t >> 5) & 63, min(59, (t & 31) * 2))
        except ValueError:
            when = None
        res.append((name, size, bool(attr & 16), when))
    return res


def fetch(host, src, dest, size, when):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    try:
        data = get(host, urllib.parse.quote(src), 600)
    except http.client.IncompleteRead as e:
        data = e.partial
    if len(data) != size:
        raise OSError(f'{src}: received {len(data)} of {size} bytes')
    with open(dest + '.part', 'wb') as f:
        f.write(data)
    if when:
        os.utime(dest + '.part', (when.timestamp(),) * 2)
    os.replace(dest + '.part', dest)
    return size


def sync_folder(host, folder, dest):
    n = 0
    for name, size, is_dir, when in listing(host, folder):
        target = os.path.join(dest, name)
        if is_dir or (os.path.exists(target) and os.path.getsize(target) >= size):
            continue
        fetch(host, f'{folder}/{name}', target, size, when)
        n += 1
    return n


def str_range(path):
    """First and last day of a daily summary file, from its header."""
    with open(path, 'rb') as f:
        h = f.read(256).decode('latin-1')
    first = dt.datetime.strptime(h[168:176], '%d.%m.%y').date()
    return first, first + dt.timedelta(days=max(0, int(h[236:244]) - 1))


def text(path):
    if not os.path.exists(path):
        return ''
    with open(path, encoding='ascii', errors='replace') as f:
        return f.read()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--archive', required=True, help='folder that holds DATALOG and STR.edf')
    ap.add_argument('--host', help='address or network name of the card')
    ap.add_argument('--tries', type=int, default=1, help='how often to look for the card')
    ap.add_argument('--wait', type=float, default=15, help='minutes between the tries')
    ap.add_argument('--log', help='log file (default: flashair_sync.log in the archive)')
    a = ap.parse_args()
    os.makedirs(a.archive, exist_ok=True)
    log = a.log or os.path.join(a.archive, 'flashair_sync.log')
    cache = os.path.join(a.archive, '.flashair_host')

    def say(text):
        line = f'[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {text}'
        if sys.stdout:                           # pythonw on Windows has no output window
            print(line)
        with open(log, 'a', encoding='utf-8') as f:
            f.write(line + '\n')

    host = None
    for i in range(a.tries):
        last = text(cache).strip()
        host = next((h for h in (a.host, last) if h and is_flashair(h)), None) or scan()
        if host:
            break
        say(f'Card not found (try {i + 1} of {a.tries})')
        if i + 1 < a.tries:
            time.sleep(a.wait * 60)
    if not host:
        return 1
    try:
        with open(cache, 'w', encoding='ascii') as f:
            f.write(host)
        nights = sorted(x[0] for x in listing(host, '/DATALOG') if x[2] and re.fullmatch(r'\d{8}', x[0]))
        done_file = os.path.join(a.archive, '.flashair_done')
        done = set(text(done_file).split())
        files, new = 0, []
        if any(re.match(r'\d{8}_\d{6}_', x[0]) and not x[2] for x in listing(host, '/DATALOG')):
            files += sync_folder(host, '/DATALOG', os.path.join(a.archive, 'DATALOG'))      # older cards: no folder per night
        elif not nights:
            raise OSError('the card has no nights in DATALOG')
        for n in nights:
            if n in done and n not in nights[-RECHECK:]:
                continue
            k = sync_folder(host, f'/DATALOG/{n}', os.path.join(a.archive, 'DATALOG', n))
            files += k
            if k:
                new.append(n)
            if n not in done and n not in nights[-RECHECK:]:
                with open(done_file, 'a', encoding='ascii') as f:   # listed only after the whole folder arrived
                    f.write(n + '\n')
        for name, size, is_dir, when in listing(host, '/'):
            if is_dir or not re.match(r'(STR|Identification)\.', name, re.I):
                continue
            target = os.path.join(a.archive, name)
            if name.lower() == 'str.edf' and os.path.exists(target):
                keep = os.path.join(a.archive, 'STR_Backup')        # the machine drops days older than about a year
                os.makedirs(keep, exist_ok=True)
                fetch(host, '/' + name, target + '.new', size, when)
                try:
                    c, d = str_range(target + '.new')
                except ValueError:
                    os.remove(target + '.new')
                    say('NOTE: STR.edf on the card is damaged; the copy in the archive stays as it is')
                    continue
                try:
                    a, b = str_range(target)
                except ValueError:                       # the copy in the archive is damaged: replace it
                    os.replace(target + '.new', target)
                    files += 1
                    continue
                if d < b:
                    os.remove(target + '.new')
                    say(f'NOTE: STR.edf on the card ends on {d}, before the one in the archive ({b}); not replaced')
                    continue
                saved = []
                for x in os.listdir(keep):
                    try:
                        saved.append(str_range(os.path.join(keep, x)))
                    except (ValueError, OSError):
                        pass                             # not a readable summary file
                # Keep the old file if days would be lost: they are neither in the new file nor in a saved copy.
                lost_end = min(b, c - dt.timedelta(days=1)) if a < c else None
                if os.path.getsize(target) > size or (lost_end and not any(x <= a and y >= lost_end for x, y in saved)):
                    k, base = 1, os.path.join(keep, f'STR-{b:%Y%m%d}')
                    while os.path.exists(base + (f'-{k}' if k > 1 else '') + '.edf'):
                        k += 1
                    shutil.copy2(target, base + (f'-{k}' if k > 1 else '') + '.edf')
                os.replace(target + '.new', target)
                files += 1
                continue
            elif os.path.exists(target) and os.path.getsize(target) == size and not name.upper().startswith('STR'):
                continue
            fetch(host, '/' + name, target, size, when)
            files += 1
        if any(x[0] == 'SETTINGS' and x[2] for x in listing(host, '/')):
            files += sync_folder(host, '/SETTINGS', os.path.join(a.archive, 'SETTINGS'))
        say(f'OK: card at {host}, {len(nights)} nights on the card, {files} files downloaded, new data for: {" ".join(new) or "none"}')
        return 0
    except (OSError, ValueError, http.client.HTTPException) as e:
        say(f'ERROR: {e}')
        return 2


if __name__ == '__main__':
    sys.exit(main())
