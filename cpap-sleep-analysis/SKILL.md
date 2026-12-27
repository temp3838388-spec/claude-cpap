---
name: cpap-sleep-analysis
description: Analyze a person's own CPAP, APAP or bilevel therapy data and explain it in plain language. Use this skill whenever the user mentions a CPAP, BiPAP, AirSense, AirCurve, DreamStation, sleep apnea, AHI, mask leak, central or obstructive apneas, an SD card from a sleep machine, OSCAR or SleepyHead, or asks "how did I sleep last night" and has such a machine, even if they do not ask for an "analysis". It interviews the user about their machine and other devices, then builds a matching toolset - card import, nightly report, long-term trend, and optional merging with Apple Watch or other wearables, a Polar H10 chest strap (sleep position and body movement), an oximeter, a smart scale and a WiFi SD card. It corrects clock differences between the devices.
---

# CPAP sleep analysis

Help a person understand their own therapy data. Only a CPAP machine with an SD card is required. Every other device is
optional, and each one answers a question that the machine cannot answer alone.

The scripts need Python 3.9+ and numpy (matplotlib only for charts): `python -m pip install numpy matplotlib`. On Mac
and Linux the command is often `python3`. They read ResMed data directly. Other brands go through a CSV export from the
free program OSCAR.

`SKILL_DIR` below means the folder of this file. Run commands from the user's own working folder, because the settings
file `cpap-config.json` is kept there. Quote paths, since they often contain spaces, and write Windows drives with a
forward slash (`"E:/"`), because a backslash before a quote breaks the command.

## 1. Set up (first use only)

If `cpap-config.json` exists in the working folder, setup is done: go to section 3.

### Interview

Ask in two short rounds and use the question tool if there is one. Do not ask for what you can detect.

**Round 1**
1. Which machine do you have (brand and model)? The label is on the bottom. "I don't know" is fine, the card tells it.
2. How can I get the data? Offer: *SD card in a card reader* (the default, suits most people), *a copy that is already on
   this computer* (also OSCAR or SleepyHead backups), *a WiFi SD card*.
3. What do you want to know? For example: last night, a trend, a settings change, why you wake up, a page for the doctor.

**Round 2**
4. Which other devices do you have? Let the user select several: *watch or ring that records sleep stages*, *chest strap
   (such as Polar H10)*, *oximeter*, *smart scale*, *none*.
5. After you put the mask on, do you usually fall asleep at once, or do you read or watch something first? Explain the
   settling-in time: the first 30 minutes after each mask-on (a break under 10 minutes does not count as a new one) are ignored in the detailed numbers, because apneas are
   counted while people are still awake, and mask adjustments look like awakenings. **Recommend it, but let the user
   choose**: `--skip-min 30` (recommended), another number, or `0` for off. The whole-night number is always shown too.

### Build the toolset from the answers

Do only the rows that apply, and tell the user in two or three lines which tools they now have.

| The user has | Read first | Do |
|---|---|---|
| ResMed AirSense, AirCurve, S9 or Lumis | [references/machines.md](references/machines.md) | `init`, then `import` |
| Another brand | [references/machines.md](references/machines.md) | `init` with notes only, then OSCAR and the `oscar` command. Skip question 5: it has no use there. |
| Watch or ring | [references/devices.md](references/devices.md) | `init --sleep-dir FOLDER`, get night files into it, then `clock --save` when there are two or more nights |
| Chest strap | [references/devices.md](references/devices.md) | `calibrate` once, then `night --strap` |
| Oximeter | [references/devices.md](references/devices.md) | `oximeter` |
| Smart scale | [references/devices.md](references/devices.md) | `trend --weight` |
| WiFi SD card, or wants one | [references/wifi-card.md](references/wifi-card.md) | `flashair_sync.py` and a daily schedule |

A user who has only the machine gets a complete result. Mention at most one extra device that would answer *their*
question, and do not push purchases.

### First import

The archive is a copy of the card on the computer. It matters because the machine overwrites old data: the daily summary
holds about one year.

```
python "SKILL_DIR/scripts/cpap.py" init --archive "ARCHIVE_FOLDER" --skip-min 30 --note "machine=..." --note "devices=..."
python "SKILL_DIR/scripts/cpap.py" import "E:/"
```

Add `--sleep-dir "SLEEP_FOLDER"` to `init` if there is a watch or ring.

Card safety, to tell the user: slide the small lock on the card to LOCK before it goes into a computer, because some
systems write files to it. **Slide it back before the card returns to the machine**, or the machine cannot record.

`import` ends with an identification of the machine, its settings and the newest night. Ask if those match reality.

### Demonstration without own data

Use a separate settings file, so that the demonstration does not count as the setup of the user:

```
python "SKILL_DIR/scripts/make_demo_data.py" demo
python "SKILL_DIR/scripts/cpap.py" init --config demo/config.json --archive demo/card --sleep-dir demo/sleep
python "SKILL_DIR/scripts/cpap.py" night --config demo/config.json --strap demo/strap/strap_acc.csv --utc-offset 0 --plot demo/night.png
python "SKILL_DIR/scripts/cpap.py" trend --config demo/config.json
```

Say clearly that this data is artificial.

## 2. Clocks

A CPAP clock is often wrong by minutes, or by an hour after a change to summer or winter time. An event then lands in the
wrong sleep stage, and the conclusion is wrong without any warning. So the scripts correct it:

- With a watch that records breathing rate (Apple Watch and others), `night`, `sleep` and `oximeter` find the difference
  by matching it with the breathing rate of the machine. This is good to about 2 minutes. Two nights must agree before the
  value counts as confirmed, because one night alone can match by chance.
- With a chest strap, `night --strap` matches chest movement with airflow. This is good to about 1-2 seconds.
- `clock --save` stores the value, so that nights without a clear match are corrected as well. Run it again after each
  change to summer or winter time, because the CPAP does not change its clock.
- Without such a device, ask the user to compare the clock on the CPAP screen with a phone, and store the difference with
  `init --clock-offset-min N` (positive if the CPAP is ahead).

The first line of each report says how the clock was corrected. If it says `NOT CORRECTED`, do not combine events with
sleep stages or with times that the user remembers, and tell them that the clock is unconfirmed. Pass on every line that
starts with `WARNING`: it means that a number can be wrong.

## 3. Answer questions

| Question | Command (each has `--help`) |
|---|---|
| New data from the card | `cpap.py import CARD` |
| How did I sleep? | `cpap.py night [DATE]` (the date comes first; then `--strap FILES`, `--blocks`, `--plot night.png`) |
| Did a settings change help? | `cpap.py trend` or `trend --split yyyy-mm-dd` |
| How many events were in real sleep, or in REM? | `cpap.py sleep` |
| Did my oxygen drop? | `cpap.py oximeter FILE` |
| Does my weight matter? | `cpap.py trend --weight FILE` |
| Another brand | `cpap.py oscar OSCAR_DAILY.csv` (one night: add `--start DATE --end DATE`) |

A night is named by the date on which it **started**. "Last night" on the morning of the 5th is the 4th. If the newest
night in the archive is older than the night in the question, say so and ask for a new import. Do not present an old
night as last night.

Read [references/interpretation.md](references/interpretation.md) before the first report, before any statement about
settings, and whenever the user asks "why". It has the meaning of each number and the mistakes that are easy to make.

### Report

Start with the answer in one sentence. Then a small table, then what it means. Keep it short; offer details instead of
adding them.

1. **Verdict**: good, usual or worse, compared with the user's own recent nights rather than with other people.
2. **Numbers**: hours; events per hour for the whole night, and after the settling-in time; asleep only and without body
   turns when that data exists. Say which number is which, because the user will compare them with the machine or its app.
3. **Leak and pressure**, only if they matter.
4. **What this means, and what is not known.** One night is weak evidence. Name the number of nights behind each claim.

Write down in `cpap-config.json` (`init --note name=text`) what the user tells you about their habits, such as "I nap with
the mask on" or "I work night shifts on Fridays". Then they do not have to repeat it.

## 4. Limits

- **Never tell the user to change pressure settings by themselves.** Explain what the data shows, and prepare options and
  questions for their sleep clinic. The machine can make central apneas worse when settings are wrong, and it cannot see
  oxygen or true sleep.
- Machine data does not diagnose. Only a sleep study measures sleep, oxygen and breathing effort together.
- Tell the user to contact a clinician soon for: oxygen below 88% for more than 5 minutes in total in a night, a new
  high rate of central apneas, AHI above 10 for several nights, or sleepiness while driving. The same is true if the
  machine or OSCAR shows Cheyne-Stokes (periodic) breathing; these scripts do not look for it. Chest pain, or severe
  breathlessness, is an emergency.
- Health data stays on the user's computer. Do not upload, publish or email it unless the user asks for exactly that.
  The scripts mask the serial number; keep it out of reports as well.
- Do not ask for WiFi or account passwords. The user types them into the device or file.
