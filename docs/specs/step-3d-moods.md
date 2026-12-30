# SPEC: Step 3d, calm and lively

Status: DONE, 2026-12-30. The owner asked for moods after step 3c.

## Why

The right music at the right moment. Measured on 2026-12-30:

- AcousticBrainz knows 23,107 of the 39,553 recordings asked about. Its ready-made moods are wrong too often on a single track ("Le déserteur" is 100 % aggressive). Seven of its measures averaged by rank give a scale that holds: a record of a lively genre is above one of a calm genre 88 times in 100, and 86 times for rock from before 1993. With the replay gain, "aggressive" and "danceable" too, old rock fell to 77: its quieter mastering passed for calm.
- Hiding known measures one by one, under the nine-measure scale: a track guessed calm from its album or genres was calm 78 times in 100 and lively 2 times; guessed lively, right 74 times and calm 3 times.
- The hour of the day was tried and left out. Over the whole history the genres differ by hour (modal jazz 1.8 times more present in the morning), but these are passing phases: learned on the past, they do not predict the listens that follow (gain of 0.000 ± 0.002 at best, a loss as soon as they count more), over 70 % of the history as over the last 180 days. How lively the music is hardly moves in the day either.

## What it does

`--mood calm` or `--mood lively` on `play`, `plan`, `playlist` and `spotify`: only the third of the music at that end of the scale. `any`, the default, is all of it.

`linernodes radio sound` asks AcousticBrainz about the recordings it was not asked about yet, 25 per request.

## Design

- **The scale.** The mean rank of a recording for average loudness, attacks per second, party, happy, and the reverse of relaxed, acoustic, sad. Without an answer: the mean of its album, else of its genres when 5 measured tracks or more carry them. Without either, a track is neither calm nor lively.
- **Kept answers.** The probabilities and measures, in `lookups.db`, one per recording; also what is not known. AcousticBrainz stopped taking new analyses in 2022, so nothing is asked twice.

## Must never happen

- A passing failure kept as "not known".
- `--mood any` giving other choices than before.

## Not here

Happy and sad: the measures do not tell them reliably. An analysis of the owned files.
