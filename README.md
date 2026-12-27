# Claude CPAP

A skill for [Claude](https://claude.com) that reads the data of **your own CPAP machine** and explains it in plain
language. Ask "how did I sleep last night?" or "did the new pressure help?" and get an answer from your data.

You need only a CPAP machine with an SD card and a card reader. Watch, chest strap, oximeter, scale and WiFi card are
optional. Claude asks what you have and sets up only that.

> **Not a medical device.** This explains data; it does not diagnose. Do not change your pressure settings because of it.
> Take the results to your sleep clinic.

## What you get

- **Nightly report**: hours, apneas and hypopneas by type, pressure, leak, possible awakenings, and a chart
- **Long-term trend**: finds your settings changes by itself and tests if a difference is larger than normal variation
- **Events during real sleep**: machines also count breath-holds while you are awake
- **Position and body turns**: which "apneas" were probably only you turning over
- **Options for your doctor**, with the reasons from your data

Example (from the artificial demo data in this repository):

```
NIGHT that started on 2025-03-20   (all times are real time; CPAP clock - 38.0 min; corrected with the chest strap, r=0.99 in 24 of 24 windows)
  whole night 6.0 h:   OA 5 (0.83/h)  CA 1 (0.17/h)  H 1 (0.17/h)  | total 7 (1.17/h)
  after the first 30 min of each mask-on, 5.5 h:   OA 4 (0.73/h)  CA 1 (0.18/h)  H 1 (0.18/h)  | total 6 (1.09/h)
  ...
  apneas: 2 during a body turn, 3 without movement, 0 that ended with movement, 0 not covered
```

## What is required and what is optional

| | Device | What it adds |
|---|---|---|
| **Required** | CPAP, APAP or bilevel machine with an SD card, and a card reader | Everything in the nightly report and the trend |
| Optional | **Watch or ring** with sleep stages (Apple Watch is supported directly) | Events in deep, core and REM sleep; removes the time awake; corrects the CPAP clock |
| Optional | **Polar H10 chest strap** | Sleep position, body turns, heart-rate jumps at events; exact clock correction |
| Optional | **Oximeter** with CSV export | Oxygen drops, and which events caused them |
| Optional | **Smart scale** (weight, BMI, body fat) | Shows if your weight and your AHI change together |
| Optional | **WiFi SD card** | Daily download without moving the card |

### Machines

| Machine | Support |
|---|---|
| ResMed Series 9 and Series 10 (S9, AirSense 10, AirCurve 10) | Direct, tested |
| ResMed Lumis | Direct, same file format, not tested |
| ResMed AirSense 11, AirCurve 11 | Direct, less tested |
| Philips, Fisher & Paykel, Loewenstein, BMC, DeVilbiss and others | Trend only, through a CSV export from the free program [OSCAR](https://www.sleepfiles.com/OSCAR/) |
| ResMed AirMini | No SD card, so not possible |

## Install

1. Install [Python](https://www.python.org/downloads/) 3.9 or newer, then: `python -m pip install numpy matplotlib`
   (on Mac and Linux: `python3`)
2. Download this repository (*Code > Download ZIP*) and unpack it.
3. Copy the folder `cpap-sleep-analysis` to the skills folder of Claude Code:
   - Windows: `C:\Users\YOU\.claude\skills\`
   - Mac and Linux: `~/.claude/skills/`
4. Open Claude Code in an empty folder for your sleep data, and write: **"Set up my CPAP analysis."**

In the Claude app, you can upload the zipped folder `cpap-sleep-analysis` as a skill in the settings instead. Claude Code
is better for this, because it can read your card and your archive directly.

**Try it without your own data:** ask Claude to "show me the CPAP skill with demo data".

## How it works

1. **Interview.** Claude asks for your machine, your other devices, your habits and your question.
2. **Import.** Slide the lock on the SD card to LOCK, and put it into the computer. Claude copies the new data to an
   archive folder and never writes to the card. Unlock the card before it goes back into the machine.
3. **Clock correction.** See below.
4. **Report.** Python scripts calculate the numbers, and Claude explains them. The numbers do not come from the language
   model.

### Clock correction

CPAP clocks are often wrong by minutes, or by an hour after a change to summer or winter time. Then an apnea appears in
the wrong sleep stage. The skill corrects this for each night:

- **Apple Watch or another watch with breathing rate**: it moves the CPAP data in time until its breathing rate matches
  the breathing rate of the watch. Good to about 2 minutes. Two nights must agree before the value counts as confirmed.
- **Chest strap**: it matches the movement of the chest with the airflow. Good to about 1-2 seconds.
- **Neither**: compare the clock on the CPAP screen with your phone, and tell Claude the difference.

If no match is found, the report says so and does not hide it.

### The first 30 minutes

Many people read, watch something or adjust the mask after they put it on. The machine still counts apneas. So the skill
**recommends to ignore the first 30 minutes** after each mask-on. This is optional: choose another time, or switch it off.
The number for the whole night is always shown too.

## WiFi SD cards

| Card | Works? |
|---|---|
| **Toshiba FlashAir W-03** | Yes, tested |
| **Toshiba / Kioxia FlashAir W-04** | Yes, same commands; not tested here |
| FlashAir W-02 | Probably; not tested |
| **SD WIFI PRO** with [CPAP_data_uploader](https://github.com/amanuense/CPAP_data_uploader) | Yes: it sends the data to a folder on your computer. You must install firmware on it. Its page says that it fails on most AirSense 11 units with the number REF 39517. |
| ez Share | Not automatic: the card uses its own WiFi network |
| Eye-Fi | No |

FlashAir cards are no longer made, so you must buy them used. A normal card and a card reader give the same data. Setup:
[wifi-card.md](cpap-sleep-analysis/references/wifi-card.md)

## Polar H10: which app?

The Polar apps do not export the movement data. You need an app that writes the accelerometer to CSV:

| Phone | App |
|---|---|
| iPhone | **ECG EKG Viewer for Polar H10** by Hvin LLC (paid, [App Store](https://apps.apple.com/us/app/ecg-ekg-viewer-for-polar-h10/id1638800836)). Tested with whole nights. Export ECG and accelerometer together. |
| Android | **Polar Sensor Logger** by Jukka Happonen (free, [Google Play](https://play.google.com/store/apps/details?id=com.j_ware.polarsensorlogger)). The skill reads its files directly; this was tested only with artificial files. Two reviews from November 2026 report missing data, so test it first. |
| Android | **Polar Recorder** (free, open source, [Google Play](https://play.google.com/store/apps/details?id=com.wboelens.polarrecorder) or as an APK from [GitHub](https://github.com/Boelensman1/PolarRecorder/releases)). It reconnects by itself. It saves JSON files, and Claude converts them first. Not tested with a real recording. |

**If you cannot find the Android apps in the store search**, use the links above. "Sensor Logger", without "Polar" in the name, is
a different app.

**Other apps** work too, if they export the acceleration as **X, Y and Z values with time stamps** to CSV. An app that only
shows a position or an ECG on the screen is not enough. Before you pay, ask the developer for a sample file.

**Before the first night**, record for 2 minutes, export the file, and look if it contains data.

First you make a 3-minute test: 30 seconds each on your back, left side, right side and stomach. After that, the skill
knows your positions. Details: [devices.md](cpap-sleep-analysis/references/devices.md)

This project has no connection to these companies or developers.

## Privacy

- The scripts run on your computer and send your data nowhere. The only network function is the optional download from
  your own WiFi card.
- Claude reads the results to explain them, so they are part of your conversation with Claude.
- The serial number of your machine is masked. Do not post your archive, `STR.edf` or the Identification files in public.

## Limits

- An AHI from a machine is not the same as an AHI from a sleep laboratory.
- Sleep stages from a watch are estimates.
- "Body turn" is a conclusion from the order of events, not a measurement of the throat.
- One night proves little. The skill says how many nights are behind a result.

## Files

```
cpap-sleep-analysis/          the skill: copy this folder
  SKILL.md                    instructions for Claude
  references/                 machines, devices, interpretation, WiFi cards
  scripts/cpap.py             the analysis program (python cpap.py --help)
  scripts/cpaplib.py          file reader and calculations
  scripts/strap.py            position, movement, heart rate
  scripts/apple_health.py     converts an Apple Health export
  scripts/flashair_sync.py    download from a FlashAir card
  scripts/make_demo_data.py   artificial test data
tests/test_skill.py           python tests/test_skill.py
```

Corrections and test reports are welcome, especially for the AirSense 11 and for Android chest-strap files. Never attach
real health data to an issue; describe the problem, or show it with the demo data.

## License

[MIT](LICENSE). No warranty.
