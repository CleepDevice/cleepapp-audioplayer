# CHANGELOG

## [2.0.0] - 2026-12-14

### Changed

- Bump to 2.0.0 for Cleep ≥ 0.2.1 delivery
- Replace postinst/postuninst shell scripts with declarative `scripts/postinst.json` and `scripts/postuninst.json`
- Add black/isort pre-commit hooks, `.codacy.yml`, `pyproject.toml`, richer `.gitignore`
- Raise `CommandError` / `InvalidParameter` instead of bare `Exception` for playbin/resource failures
- Default apt deps slimmed to MP3 core: `python3-gst-1.0`, `plugins-base`, `plugins-ugly`, `gstreamer1.0-alsa` (drop `plugins-good` / `plugins-bad` from postinst)
- Supported formats follow installed packs: MP3+Ogg by default; FLAC when `plugins-good` is installed

### Added

- Playlist crossfade via `CrossfadeEngine` (`set_crossfade` / config `crossfade_ms`)
- UI setting for playlist crossfade duration
- Config UI success toast after fade / crossfade save
- Optional codec pack install (`plugins-good` / FLAC) from config UI with progress (`get_codec_packs`, `install_codec_pack`)

### Fixed

- `postinst.json`: drop optional `gstreamer1.0-tools` from apt list; set `apt_timeout: long` for GStreamer installs on slow ARM

- Player dialog: volume slider, shuffle, remove track, and `$ctrl` bindings (legacy `audioplayerCtl` leftovers)
- Players list subtitle artist/album string concatenation precedence
- Playlist index drift on `add_track` / `remove_track`; hard cap at `MAX_PLAYLIST_TRACKS`
- Playbin track changes force `playback.update` (EOS / duration / new track)
- Auto-crossfade advances playlist index only after a successful transition; process errors no longer escape the module loop
- `set_crossfade(0)` tears down live `CrossfadeEngine` instances (frees audio sink)
- Crossfade: TAG/duration bus handling, short-track guard, freeze fade while paused, incoming EOS advances playlist
- Players list pause/stop use the clicked player id; volume slider min matches backend (1–100)
- Metadata completeness no longer requires bitrate; previous on first track restarts current

## [1.4.0] - 2026-09-11

### Changed
- Replace manual GStreamer pipelines with playbin (simpler internals, format auto-detection)
- Reuse playbin instance across tracks and pause/resume for faster playback resume

### Added
- Configurable fade-in / fade-out durations (`set_fade` command)
- Internal audio sink selection (auto/alsa) for future hardware app integration
- Auto-recreate playbin on failed resume, restoring track position

## [1.3.0] - 2024-10-14

### Fixed
- Fix documentation

### Updated
- Migrate to Cleep components

## [1.2.0] - 2023-03-11

### Fixed
- When playback stopped on UI, player stays alive

### Added
- Add way to configure repeat/shuffle playlist options at player creation
- Add function to start playback of specific playlist track

## [1.1.0] - 2022-01-14

### Added
_ Create player silently (do not start music after player created)
_ Add shuffle playlist option after playlist repeated
_ Improve command parameters checking
_ Add force_play and force_pause to pause_playback command to force player state
_ Add volume parameter to pause_playback to change player volume at once
_ Update event returns internal state instead of Gst state

### Fixed
_ Fix playlist index overflow when shuffling playlist

## [1.0.0] - 2021-10-12

### Added
- First release
