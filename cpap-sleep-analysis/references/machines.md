# Machines

## Which machines work, and how

| Machine | Way in | Status |
|---|---|---|
| ResMed Series 9 and Series 10 (S9, AirSense 10, AirCurve 10) | direct | tested |
| ResMed Lumis | direct | same file format, not tested |
| ResMed AirSense 11, AirCurve 11 | direct | same folder and file types; less tested, so check the first report against the screen |
| ResMed AirMini | none | has no SD card |
| Philips DreamStation, Fisher & Paykel, Loewenstein, BMC, DeVilbiss, Yuwell and others | OSCAR export | trend only |

ResMed cards have a `DATALOG` folder and a file `STR.edf`. `cpap.py detect PATH` says what is on a card.

**AirSense 11** is often used without a card, and then only its app has data. It records to a card as soon as one is
inserted, from that night on.

**No card in the machine?** Any normal SD card of 32 GB or less works. The machine formats the folder structure itself.
Detailed data starts with the first night with a card. It cannot be recovered for earlier nights.

## Copying the card

1. Turn off the therapy and wait until the card symbol disappears from the screen.
2. Remove the card and slide its lock to LOCK.
3. Run `cpap.py import DRIVE`. Drive examples: `"E:/"` on Windows, `/Volumes/NAME` on a Mac, `/media/USER/NAME` on Linux.
4. Unlock the card and put it back. A locked card makes the machine show an error, and nothing is recorded.

The import copies only new files, never writes to the card and never deletes from the archive. The machine drops days that
are older than about one year from `STR.edf`. So before the file is replaced, the import saves the old one in `STR_Backup` if
any of its days would be lost.

Use one archive folder for each machine. After a machine change, start a new archive and run the reports for both.

## A copy that already exists

- **OSCAR** keeps the card files in `OSCAR_Data/Profiles/NAME/ResMed_SERIAL/Backup`, if the backup option was on.
- **SleepyHead** uses a similar structure in its own data folder.

Both layouts (one folder per year, also with compressed `.edf.gz` files) can be read. Point `init --archive` at a **copy**
of the folder that contains `DATALOG`, not at the folder of the other program.

## Other brands through OSCAR

OSCAR is free and open source, and it reads most brands: https://www.sleepfiles.com/OSCAR/

1. Install OSCAR, make a profile, and import the card.
2. Set the language to English. Select *File > Export Data > CSV Export Wizard*, the type **Daily**, and the full range.
3. Run `cpap.py oscar FILE.csv`. Add `--split yyyy-mm-dd` to compare before and after a change. Settings are
   not in this export, so ask the user for the dates of changes.

The export has one line per day, so there is no pairing with sleep stages or a chest strap. For questions about one
night, ask the user for screenshots of the OSCAR daily page and explain them with interpretation.md.

Other brands count events with other rules. Compare a person with themselves on one machine, not across brands.

## When something does not fit

| Message or sign | Usual cause |
|---|---|
| `no DATALOG folder` | another brand, an empty card, or the wrong drive |
| `STR.edf ends N days before the newest night` | only DATALOG was copied; run the import again |
| `damaged or empty files skipped` | power was cut at the start of a session; harmless |
| `event file ... missing` or `Incomplete files` | the copy was interrupted; import again. Do not report an AHI for this night. |
| Night not found | the date is the date on which the night *started*, and the day changes at noon |
| Sleep during the day, for shift workers | a sleep that starts before noon belongs to the date of the day before; one that starts after noon belongs to the same date |
