# Optional devices

Contents: [What each device adds](#what-each-device-adds) · [Watch or ring](#watch-or-ring) ·
[Chest strap](#chest-strap-polar-h10) · [Oximeter](#oximeter) · [Smart scale](#smart-scale)

## What each device adds

| Device | Question it answers | What it cannot do |
|---|---|---|
| Watch or ring | Was I asleep? In which stage do the events happen? | Stages are estimates; short awakenings are often missed |
| Chest strap | In which position did I sleep? Did I move during the "apnea"? | It does not measure sleep |
| Oximeter | Did my oxygen drop? | It does not say why |
| Smart scale | Do weight changes go together with the AHI? | Its body fat value is only an estimate |

## Watch or ring

The scripts read one JSON file per night from the sleep folder (`init --sleep-dir FOLDER`).

**Apple Watch, by export file.** On the iPhone: Health app > profile picture > *Export All Health Data*. Move
`export.zip` to the computer, then:

```
python "SKILL_DIR/scripts/apple_health.py" export.zip --out "SLEEP_FOLDER" --start 2025-01-01
```

This also writes `body_weight.json` if a scale is connected to Apple Health.

**Apple Watch, by the Claude app on the phone.** If the user has connected Apple Health to Claude on the phone, this
avoids the large export. They can paste this there, with their own cloud folder:

> Export last night's sleep from Apple Health as one JSON file named `sleep_YYYY-MM-DD.json` (date on which the night
> started) and save it to FOLDER. Use this structure: `{"schema": "sleep-night/1", "night": "YYYY-MM-DD", "device":
> "watch model", "stages": [["start", "end", "Core|Deep|REM|Awake"]], "respiratory_rate": [["time", value]]}`. Use full
> local times such as `2025-01-31T23:10:00`. Include EVERY breathing-rate reading, not averages, because they are used
> to correct the clock of my CPAP machine.

**Other wearables** (Garmin, Fitbit, Oura, Samsung, Withings and others): ask for their export, look at it, and convert
it to the structure above with a short script. "Light" sleep is the same as `Core`. Keep the times local.

Times with a zone (`Z`, `-05:00`) are converted to the time zone of this computer. Times without a zone are used as they
are. For nights in another time zone, or on a computer that uses UTC (cloud computers, the Claude app), give
`apple_health.py --utc-offset HOURS` with the time zone of the bedroom. This is one fixed value: for a longer period, run it
once for summer time and once for winter time, with `--start` and `--end`. The chest-strap commands have the same option.

**Check the setup**: sleep tracking must be on, and the watch needs enough charge for the night. Sleep stages need watchOS 9
or newer (Series 4, SE, or newer).

**What to remember**
- Watches find sleep well, but they often count quiet wakefulness as light sleep. If a sleep mode stays on in the
  morning, the time in bed after waking can be recorded as sleep too. Ask the user when they really woke up.
- "No watch data" is not "awake". Report it as unknown.
- The user can sleep without the mask. The reports cover only the time with the mask on.

## Chest strap (Polar H10)

The machine measures only air. When a person holds their breath while turning over, it sees no air and often counts an
obstructive apnea. The strap shows the turn. It also shows the position, because many people have more apneas on the back.

### Which app records the data

The Polar apps do not export acceleration. The app must write **raw acceleration (X, Y, Z) with time stamps to CSV**.

| Phone | App | Notes |
|---|---|---|
| iPhone | **ECG EKG Viewer for Polar H10** (Hvin LLC, paid, App Store id 1638800836) | Tested: it recorded whole nights. Export the accelerometer alone (200 samples/s), or ECG and accelerometer together (130 samples/s). **Together is better**: a smaller file, and it adds heart rate. |
| Android | **Polar Sensor Logger** (Jukka Happonen, free, Google Play `com.j_ware.polarsensorlogger`) | Its file layout is supported, but was tested only with artificial files. Needs H10 firmware 3.0.35 or newer. Select the ACC and ECG streams; it saves two text files (`..._ACC.txt`, `..._ECG.txt`), so give both to `--strap`. The scripts use its phone time, so a wrong clock in the strap does not matter. Two reviews from November 2026 report missing data, so make a 2-minute test first. Direct link: https://play.google.com/store/apps/details?id=com.j_ware.polarsensorlogger |
| Android | **Polar Recorder** (free, open source, Google Play `com.wboelens.polarrecorder`, or an APK from https://github.com/Boelensman1/PolarRecorder/releases) | Reconnects by itself and runs as a background service. Not tested with a real recording. Select ACC and ECG. It saves a folder with `ACC.jsonl` and `ECG.jsonl`; convert them first, see below. |

On Android, switch off the battery optimization of the phone for the app, or the phone can stop it in the night. The app
"Sensor Logger", without "Polar" in the name, is a different app.

**Files from Polar Recorder**: each line is a JSON object with `phoneTimestamp` (Unix milliseconds) and a list `data` with
`timeStamp` (nanoseconds) and `x`, `y`, `z` or `voltage`. This makes CSV files that `--strap` can read:

```python
import glob, json, sys                           # python convert.py RECORDING_FOLDER
for kind, cols in (("ACC", ("x", "y", "z")), ("ECG", ("voltage",))):
    lines = [json.loads(s) for f in glob.glob(f"{sys.argv[1]}/{kind}*.jsonl") for s in open(f, encoding="utf-8") if s.strip()]
    if not lines:
        continue
    first = min(lines, key=lambda r: r["phoneTimestamp"])
    shift = first["phoneTimestamp"] * 1_000_000 - first["data"][-1]["timeStamp"]     # use the clock of the phone
    rows = sorted({(d["timeStamp"] + shift, *(d[c] for c in cols)) for r in lines for d in r["data"]})
    with open(f"{sys.argv[1]}/{kind}.csv", "w") as f:
        f.write("Timestamp," + ("X,Y,Z" if kind == "ACC" else "ECG") + "\n" + "\n".join(",".join(map(str, r)) for r in rows))
```

**Other apps** work if they export X, Y and Z acceleration with time stamps to CSV. A position or an ECG that is only shown
on the screen is not enough. If the user has such a file with other column names, look at it and rename the columns.

Expect up to 200 MB for a night on the iPhone. Apps change: before the user pays for one, tell them to check that it still exports
the accelerometer to CSV.

### Use

1. **Calibrate once**, about 3 minutes: start a recording and lie for 30 seconds on the back, the left side, the right
   side and the stomach. Export it, then:
   `cpap.py calibrate FILE.csv --order back,left,right,stomach`
2. **At night**: wet the electrodes, wear the strap the same way each night, connect the phone to its charger, start the
   recording when the mask goes on, and lock the phone.
3. **In the morning**: export the CSV and run `cpap.py night --strap FILE1.csv FILE2.csv`. Several files for one night are
   fine, in any order, also when they overlap.

Time stamps in Polar files are in UTC. The script uses the time zone of the computer. If the recording was made in
another zone, give `--utc-offset HOURS`.

### Reading the result

| Label | Meaning |
|---|---|
| `BODY TURN` | Strong movement was already there, or started within 5 seconds after the breathing stopped. Probably a breath-hold while turning, not a closed throat. |
| `ended with movement` | Movement came later: typical for a real apnea that ended with a short awakening. |
| `no movement` | The person lay still. |

If the chest movement does not match the airflow, the report gives a warning and shows no labels. The calibration must be
a separate short recording; a full night is refused.

This is an inference from the order of events and not a diagnosis. Only a sleep study can confirm the cause. Say
"probably". A heart-rate rise of 15 or more also points to an awakening.

Look at the REM minutes for each position before you compare positions. Apneas gather in REM, so a position without REM
looks better than it is.

## Oximeter

Useful are devices that store a reading at least every 4 seconds and export CSV, such as Wellue/Viatom rings and wrist
devices or CMS50-type finger devices. `cpap.py oximeter FILE.csv` finds the columns itself. If the date can be read in two
ways (03/04/2025), the script stops and asks for `--time-format`. If the file has only clock times, add `--date yyyy-mm-dd`.
Drops are paired with CPAP events only if the CPAP clock is corrected.

A ResMed machine with its own oximeter module writes oxygen data to the card. The scripts do not read that yet.

Smartwatches measure oxygen only now and then. They are not suitable for finding short drops.

## Smart scale

`cpap.py trend --weight FILE` accepts:
- `body_weight.json` from `apple_health.py`, or from the phone app with
  `{"weight": [{"date": "2025-01-31", "value": 82.4, "unit": "kg"}]}`
- a CSV with a date column and a weight column in kg or lb, as most scale apps export

Compare only within one settings period (`--start`, `--end`). A small weight range cannot show an effect, so "no relation"
then means "not visible in this data". BMI does not separate muscle from fat, and scales estimate fat mostly from weight.
