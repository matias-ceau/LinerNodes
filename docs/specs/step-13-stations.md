# Step 13: two stations on the air

Asked by the owner on 2026-12-31: the live radio must be a radio, that nobody pauses or skips. Its programme must be thought out, mix what they love with what they own and never explored, and hold together from one track to the next while the genre may change completely. A second station plays whole records.

## What the owner sees

- **Radio en continu** cannot be paused, skipped or moved. The big button turns it off. Turned on again, it is where the clock says. The headphones and the car only know "pause": there too, it turns the radio off.
- **Vinyle** plays one record after the other, whole, in the order of its tracks. The host presents it before the first one, and says nothing until the next. Who joins in the middle reads and hears the presentation on the player.
- **Opinions stay.** They change nothing of what is on, not even "never again": they change what is planned after it.
- Both are on the first screen, in the car, and by voice ("vinyle", "disque").

## The clock

- `aired` has a station, and the host has their time on the air (`lead`, `voices`): a voice is no longer played over the clock, it is part of it. It is only added to a track that begins in more than 75 seconds, so that every phone has heard of it.
- `POST /live` no longer moves anything. It says that somebody listens, which is when the AI thinks and the host is recorded. A phone more than 45 seconds away from the air, after a tunnel, joins it again at the end of the track.

## The programme

1. **The links choose at once**, with nobody listening and for nothing: the graph as before, now with how the files sound (`radio/near.py`, twelve scales of AcousticBrainz), and a balance: the more known tracks lately, the more unknown ones next.
2. **The AI thinks out what follows**, once somebody listens (`radio/programming.py`). It gets about a hundred candidates, a third loved, the rest never heard: some a true link away, some that sound alike, some from albums never opened. With them go their credits, sound, the owner's notes, last opinions and wishes, and all the true links between them. It gives an order and the reason of each passage. A programme of only known or only unknown tracks is refused.
3. **A second look checks each reason** against the facts. What does not hold is made plainer or left out: the host tells it aloud.

It uses the owner's subscription only (`agy`), never the paid credit. When it does not answer, step 1 goes on. `host.programmer` in the configuration names another model.

## Records

A record is an album of which no track is missing, one file for each place, of 20 to 100 minutes. Tracks longer than 15 minutes, left out elsewhere, are played there.
