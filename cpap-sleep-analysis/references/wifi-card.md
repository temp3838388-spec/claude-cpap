# WiFi SD card (optional)

A WiFi card stays in the machine, and the computer collects the data every day. It is a convenience only: a card reader
gives exactly the same data. Recommend it to people who want a daily report without moving the card.

## Which cards work

| Card | Works with this skill | Notes |
|---|---|---|
| **Toshiba FlashAir W-03** | Yes, tested in a ResMed Series 10 machine | Joins the home WiFi. No longer made; sold used. |
| **Toshiba / Kioxia FlashAir W-04** | Yes, same commands; users report that it works in ResMed 10 machines | The last version. No longer made. The maker ended its PC software in 2025 and its phone app in 2026, so set it up with the CONFIG file below. |
| FlashAir W-02 | Probably, same commands, not tested | Old and slow. The first FlashAir model (class 6, without a W number) cannot join a home network. |
| **SD WIFI PRO** (FYSETC) with the free [CPAP_data_uploader](https://github.com/amanuense/CPAP_data_uploader) firmware | Yes, without a script from this skill | It sends the data to a shared folder on the computer or NAS: use that folder as the archive. The user must install the firmware. Its page lists ResMed Series 9, 10 and 11, but says that it fails on most AirSense 11 units with the number REF 39517. Check that page before you buy. |
| ez Share | Not automatic | The card makes its own WiFi network, so the computer must leave the home network for each download. Community scripts exist for Mac and Linux; then use `cpap.py import` on the result. |
| Eye-Fi | No | The service was closed. |

All of them use 2.4 GHz WiFi only. They are third-party accessories that the CPAP maker does not support; the user decides
about that. Used cards are sometimes copies, so advise a seller with returns.

## Set up a FlashAir

The settings are in the hidden file `SD_WLAN/CONFIG` on the card. Make a copy of the file first. Then change or add only
these lines, and leave the others as they are:

```
APPMODE=5
APPNAME=mycpap
APPSSID=name of the home WiFi
APPNETWORKKEY=WiFi password
```

- `APPMODE=5` means: join a home network at power-on.
- **The user types the password in the file.** Do not ask for it in the chat, and do not print the file: the password is
  readable until the card starts for the first time, and then the card replaces it with asterisks.
- `APPSSID` must match the network name exactly, with capitals and spaces. This is the most common error.
- Do not format the card with the computer. That can remove the WiFi function until the maker's tool repairs it.
- Eject the card, unlock it, and put it into the machine. The card connects about one minute after it gets power.

## Download

```
python "SKILL_DIR/scripts/flashair_sync.py" --archive "ARCHIVE_FOLDER"
```

It looks for the card at the last known address and then in the whole home network, so a changed address is not a problem.
With `--host NAME_OR_ADDRESS` it is faster. It downloads only new nights, checks the newest three again, never changes
the card, and writes `flashair_sync.log` in the archive. The first run can take hours if the card holds years of data: do
the first copy with a card reader and `cpap.py import`.

## Every day

Schedule it for a time when the machine is plugged in but **not** in use, for example 11:00. ResMed 10 machines switch the
card off and on during therapy. Offer to set up the schedule, show the exact command, and get a yes first.

- **Windows**, in PowerShell. `pythonw.exe` prevents a black window:

  ```powershell
  $a = New-ScheduledTaskAction -Execute "C:\path\pythonw.exe" -Argument '"C:\path\flashair_sync.py" --archive "C:\path\archive" --tries 4'
  $t = New-ScheduledTaskTrigger -Daily -At 11:00
  $s = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
  Register-ScheduledTask -TaskName "CPAP download" -Action $a -Trigger $t -Settings $s
  ```
- **Mac or Linux**, `crontab -e`:
  `0 11 * * * /usr/bin/python3 "/path/flashair_sync.py" --archive "/path/archive" --tries 4`

The computer must be on and in the same network at that time. On a day when the machine is packed for travel, the log says
"Card not found", and the next run collects everything.

## Problems

| Sign | Check |
|---|---|
| Card not found | Is the machine plugged in? Is `APPSSID` exact? Is 2.4 GHz on? Is the computer in the same network, not in a guest network or a VPN? |
| It worked, then stopped | New router or WiFi name, or the card was formatted |
| The machine reports a card error | The card is locked, or it needs to be put in again |
| `received N of M bytes` | Weak WiFi inside the machine; run it again, nothing is lost |
