# SPEC: Step 3d, calm and lively

Status: IN PROGRESS, 2026-12-30. The owner asked for moods after step 3c.

## Why

The right music at the right moment. Measured on 2026-12-30:

- AcousticBrainz knows about half of the recordings. Its ready-made moods are wrong too often on a single track ("Le déserteur" is 100 % aggressive). Nine of its measures averaged by rank give a scale that holds: Bach, "Peace Piece" and Leonard Cohen at one end, Métal Urbain and Outkast at the other.
- The hour of the day was tried and left out. Over the whole history the genres differ by hour (modal jazz 1.8 times more present in the morning), but these are passing phases: learned on the past, they do not predict the listens that follow (gain of 0.000 ± 0.002 at best, a loss as soon as they count more), over 70 % of the history as over the last 180 days. How lively the music is hardly moves in the day either.

## What it does

`--mood calm` or `--mood lively` on `play`, `plan`, `playlist` and `spotify`: only the third of the music at that end of the scale. `any`, the default, is all of it.

`linernodes radio sound` asks AcousticBrainz about the recordings it was not asked about yet, 25 per request.

## Design

- **The scale.** The mean rank of a recording for loudness (twice, two measures), attacks per second, aggressive, party, danceable, and the reverse of relaxed, acoustic, sad. Without an answer: the mean of its album, else of its genres when 5 measured tracks or more carry them. Without either, a track is neither calm nor lively.
- **Kept answers.** The probabilities and measures, in `lookups.db`, one per recording; also what is not known. AcousticBrainz stopped taking new analyses in 2022, so nothing is asked twice.

## Must never happen

- A passing failure kept as "not known".
- `--mood any` giving other choices than before.

## Not here

Happy and sad: the measures do not tell them reliably. An analysis of the owned files.
