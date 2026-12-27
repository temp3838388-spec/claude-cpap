# Interpretation

Contents: [Numbers](#numbers) · [Easy mistakes](#easy-mistakes) · [Why do I wake up?](#why-do-i-wake-up) ·
[Settings](#settings-options-for-the-clinic) · [A page for the doctor](#a-page-for-the-doctor)

## Numbers

| Term | Meaning | Usual target |
|---|---|---|
| AHI | Apneas and hypopneas per hour with the mask on | below 5; many people reach 1-3 |
| OA, obstructive apnea | No air for 10 s or more, throat closed | |
| CA, central or clear-airway apnea | No air for 10 s or more, throat open: no effort to breathe | below 5 |
| H, hypopnea | Clearly less air | |
| UA | Apnea that could not be classified, often because of leak | |
| Leak | Unintended leak in L/min; ResMed calls 24 or more large | 95th percentile below 24 |
| EPAP / expiratory pressure | Keeps the throat open; the most important value for obstructive apneas | |
| IPAP / inspiratory pressure | EPAP plus pressure support; helps to breathe in, works more on hypopneas | |
| PS, pressure support | IPAP minus EPAP; more support can cause more central apneas in some people | |
| Flow limitation, snore | Early signs of a narrow throat; automatic modes react to them | near 0 |

A ResMed machine writes the time at which an event **ended**.

## Easy mistakes

**Counting time awake.** The machine cannot know if a person sleeps. Breath-holds, swallowing, talking and turning in bed
are counted as apneas. A sleep laboratory counts only sleep. That is why there are up to four numbers: whole night, after
the settling-in time, asleep only, and without body turns. The last two are nearer to a laboratory value but still
estimates.

**Cause and time.** Before you write that A caused B, check that A came directly before B in the event list or the
half-hour table. A leak an hour earlier did not cause an awakening.

**Few nights.** The AHI changes from night to night by a factor of two in many people. `trend` mixes all nights randomly,
many times, and prints how often two mixed groups differ as much as the real ones. A small percentage means that normal
variation is an unlikely explanation. It does not prove the cause: a new mask, a cold or less alcohol in the same weeks
can also explain a change. With fewer than 14 nights in each group, call the result preliminary. A change made
after a run of bad nights looks good by itself, because bad runs end.

**Rates from short times.** One event in 5 minutes is "12 per hour" and means nothing. The report marks parts shorter than
30 minutes.

**More pressure is not always better.** It can raise leak, swallowed air and central apneas. If the pressure before the
obstructive apneas went up and their rate did not fall, more pressure is probably not the answer.

**REM.** Muscles relax in REM, so more obstructive events there are common. Breathing in REM is also irregular by nature,
so some short "central" events are normal.

**Automatic modes react late.** They raise the pressure after they see a problem. Events at the start of a REM period can
come before the rise.

**The user knows more about the night than the data.** If they say that they were awake, reading or in the bathroom, use
it, and correct your statement without defending it.

## Why do I wake up?

`sudden large breaths` in the night report are an indirect sign of a short awakening. For each one, look at the two
minutes before it:

| Before the awakening | Points to |
|---|---|
| Apnea or hypopnea, then a large breath | the breathing event |
| Large leak that starts just before | the mask |
| Fast pressure rise without an event | the pressure |
| Nothing | something else: noise, bladder, pain, light, stress, reflux, alcohol |

Say how many of the awakenings fit each row. Most people have some without a reason in the data.

## Settings: options for the clinic

Prescription settings belong to the user and their clinic. If the user asks for suggestions, give two or three options
with the reason **from their data**, the cost of each one, and what would show that it worked. Then let the clinician
decide. Change one thing at a time, and use at least 1-2 weeks for each step.

| What the data shows | Option to discuss | Possible cost |
|---|---|---|
| Obstructive apneas start while the pressure is near the minimum | higher minimum (EPAP) pressure | leak, swallowed air |
| The pressure stays at the maximum and events continue | higher maximum | leak, comfort |
| Many central apneas, with bilevel or EPR | less pressure support or EPR | breathing in feels harder |
| Automatic pressure moves much, sleep is broken | narrower range or fixed pressure | less reaction in REM or on the back |
| Events mostly on the back | position training or a position aid | comfort |
| Large leaks | mask fit, size, new cushion, mouth leak | |
| Events stay high in spite of changes | sleep study with titration | one night in a laboratory |

Other things that belong in the talk with the clinic: an oral appliance (alone or with CPAP), weight, alcohol in the
evening, sedatives and opioids, and nasal congestion.

After a change, `trend` splits the periods by itself, because it reads the settings from the machine. Check there that the
new settings are really active.

## A page for the doctor

If the user wants one: one page, no jargon, no serial number. Machine and mode; settings now and before with dates; table
of the periods with nights, hours, AHI, OA, CA, H and 95th percentile leak; the user's symptoms in their own words; two or
three questions. Mark estimates (sleep stages, body turns) as such. Ask before you add anything from other devices.
