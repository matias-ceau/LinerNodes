# SPEC: Step 6, the host between the tracks of Spotify

Status: DONE, 2026-12-30.

## Why

The owner listens mostly on Spotify, on the phone, and asked for this: stop the stream, let the host speak, start Spotify again. They know that Spotify's rules do not want its tracks mixed with other sounds, and decided it for their own listening.

## What it does

```text
linernodes radio spotify --host [--every 4]
linernodes radio serve [--port 8379]
android/build.sh app linernodes.apk
```

- `spotify --host` writes the playlist, and keeps the voices and the program in `host/`, beside the databases.
- `serve` gives them to the app, and a page to install it. It listens to this machine only: `tailscale serve` opens it to the owner's devices.
- The app hears from Spotify which track begins, takes the sound for a moment, plays the piece, and gives the sound back. Android has Spotify pause and go on. When it does not go on, the app presses play.
- Its notification has "J'aime", "Plus jamais" (which also skips) and "Passer".

## Design

- **No control of the account.** Android shows the app the player of Spotify (its media session), once the owner gives it "notification access"; it reads no notification. Without that access, it waits for what Spotify announces when its "Device Broadcast Status" is on. Nothing goes through Spotify's API.
- **Only when it is true.** A piece names the track before: the app stays silent when another one was played.
- **Only where it is heard.** When Spotify plays on another device, the phone stays silent.
- **Without network.** The voices are fetched ahead and kept on the phone.
- **It says why it stays silent.** The app sends its journal to the radio: `journalctl --user -u linernodes-radio`.
- The service starts when the app is opened, and never by itself: Android 17 gives no sound to the others.
- The app is plain Java without any library, and `build.sh` needs no Gradle.

## Tested

On an emulator of Android 17 with its strict audio rules, screen off, against `android/fake-spotify`, which pauses and goes on as a music app does. The real Spotify app cannot be tested there: on the owner's phone, the first version, which only waited for the announcements, stayed silent.

## Not here

The same on the computer.
