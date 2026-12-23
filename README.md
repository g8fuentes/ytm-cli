# ytm-cli

A keyboard-driven YouTube Music player for the terminal.

## Install

### With Nix

Try it without installing:

```bash
nix run github:g8fuentes/ytm-cli
```

Or add it as a flake input, which brings mpv, ffmpeg and yt-dlp along:

```nix
# flake.nix
inputs.ytm-cli = {
  url = "github:g8fuentes/ytm-cli";
  inputs.nixpkgs.follows = "nixpkgs";
};

# then, in a NixOS or home-manager module
home.packages = [ inputs.ytm-cli.packages.${pkgs.stdenv.hostPlatform.system}.default ];
# or environment.systemPackages, or overlays = [ inputs.ytm-cli.overlays.default ]
# and use pkgs.ytm-cli
```

### With pip

Python 3.11 or newer. mpv and ffmpeg are programs rather than Python packages,
so they come from your system first:

```bash
sudo apt install mpv ffmpeg        # Debian, Ubuntu
sudo dnf install mpv ffmpeg        # Fedora (ffmpeg from RPM Fusion)
sudo pacman -S mpv ffmpeg          # Arch
brew install mpv ffmpeg            # macOS
```

Then the app itself, ideally with [pipx](https://pipx.pypa.io) so it gets an
environment of its own:

```bash
pipx install git+https://github.com/g8fuentes/ytm-cli
# or: pip install git+https://github.com/g8fuentes/ytm-cli
# or, from a clone: pip install .
```

yt-dlp is installed along with it, and the app hands its path to mpv, so
streaming works even when pipx keeps it off your `PATH`. If mpv is missing,
`ytm` says so and stops; without ffmpeg it starts, warns, and only downloads
fail. Desktop notifications use `notify-send` (libnotify) on Linux when it is
installed.

To update: `pipx upgrade ytm-cli` (or `pip install -U` the same URL).

## How it works

- **ytmusicapi** for search and account data (playlists, liked songs)
- **mpv** runs as a daemon, driven over its JSON IPC socket, and dies with the app
- **yt-dlp** both streams (through mpv's `ytdl_hook`) and downloads for offline
- **dbus-fast** connects Bluetooth buttons and media keys (Linux)
- **textual** draws the interface, **textual-image** the album art

Downloads land in `$XDG_DATA_HOME/ytm-cli/music/` (changeable in settings), with
a SQLite library in `$XDG_DATA_HOME/ytm-cli/library.db`. The mpv socket lives in
`$XDG_RUNTIME_DIR/ytm-cli/` (unix socket paths are capped near 108 bytes, so it
has to stay short — and that is where PipeWire's socket is found too).

## Commands

There are only three, because everything else is a keystroke in the player:

```bash
ytm                                 # open the player
ytm auth login                      # sign in
ytm auth logout                     # forget the credentials
```

## The player

```
 Playlists   Queue (12)   Lyrics                                    ? keys
┌ playlists ───────┐┌ Car Music (119) ─────────────────────────────────┐
│ All downloads    ││ ● Blue in Green — Miles Davis                    │
│ Car Music        ││ ↓ So What [25%] — Miles Davis                    │
│ Liked Music      ││ ○ Blue Train — John Coltrane                     │
└──────────────────┘└──────────────────────────────────────────────────┘
 ┌────────┐
 │        │  ▶  Miles Davis — Blue in Green
 │ cover  │  ████████████████████████████████████████████████████████
 │        │  1:12 / 5:37  -4:25  ·  playing  ·  track 3 of 12  ·  volume 60%
 └────────┘  album Kind of Blue  ·  on disk · opus · 144 kbps · 48 kHz
```

**Playlists**, **Queue** and **Lyrics** are tabs; `tab` cycles through them, or
click one. The list that has the focus gets a coloured border, the others a grey
one. At the right end of the tab row, **`? keys`** is a reminder: `?` (or a
click on it) opens a floating list of every key, and `esc` closes it.

The player takes the bottom fifth of the screen: the album cover, `Artist —
Title`, the seek bar, and below it everything else about the song — elapsed and
remaining time, state, queue position, volume, album, and whether it plays from
disk or streams, with codec, bitrate and sample rate. **Click anywhere on the
seek bar to jump there, or drag along it**; the song only moves when you let go.
It is all redrawn twice a second from mpv itself, so it stays right no matter
what changed the state.

Each time the song changes, a desktop notification shows the title, artist,
album and cover (`notify-send` on Linux, so dunst, mako, GNOME and the like;
`osascript` on macOS). Each one replaces the last instead of stacking up.

The cover is drawn with the terminal's own image protocol (kitty graphics, or
sixel) at full resolution, and only falls back to coloured half-blocks on a
terminal with neither. It comes from the video's thumbnail, trimmed of its black
bars to the square cover, and is cached under `$XDG_DATA_HOME/ytm-cli/art/`.

| key | does |
| --- | --- |
| `?` | show every key; `esc` closes it |
| `tab` | cycle the Playlists, Queue and Lyrics tabs |
| `←` `→` | move between playlists and tracks |
| `↑` `↓` | move within a list |
| `enter` | **playlist:** open it. **track:** play it now. **queue:** jump to it |
| `ctrl+p` | play the open playlist from end to end |
| `a` | add the selected track to the end of the queue |
| `d` | download — **track:** just it. **playlist:** all of it |
| `x` | undownload — **track:** just it. **playlist:** all of it |
| `c` | clear the queue |
| `space` | play/pause |
| `n` / `b` | next / previous track |
| click | on the seek bar: jump there; drag to scrub |
| `+` / `-` | volume |
| `l` | play Liked Music |
| `s` | sync playlists from your account |
| `/` | search YouTube Music (`esc` cancels) |
| `ctrl+s` | settings |
| `ctrl+t` | themes |
| `q` | quit, which stops the music too |

### Bluetooth buttons and media keys

On Linux, the play, pause, next and previous buttons of a Bluetooth headset,
speaker or car control the player, whichever window has the focus. ytm registers
with BlueZ directly, so it needs no `mpris-proxy` and no key bindings in your
window manager, and devices with a display get the title, artist and album.
**Stop** pauses, so that it does not cost you the queue.

It holds the buttons while a song is loaded, paused ones included, and lets go
when the queue is empty or ytm closes. BlueZ gives the buttons to one player at a
time, so if another one registered first, they stay with it.

ytm is also a regular MPRIS player (`org.mpris.MediaPlayer2.ytm`), so desktop
media controls, status bars and `playerctl` see it, and the keyboard's media keys
work wherever those are set up.

### Themes (`ctrl+t`)

Every base16 scheme from [tinted-theming](https://github.com/tinted-theming/schemes)
— the collection behind the tinted gallery, 303 of them — plus Textual's default.
Type to filter, move with the arrows to preview the theme live on the whole app,
`enter` to keep it, `esc` to put the previous one back. The choice is saved and
comes back on the next start.

The scheme roles map the usual way: `base00`–`base02` the backgrounds from
darkest up, `base05` the text, `base0D` (blue) the primary colour and the
filled seek bar, `base0B` (green) downloaded tracks, `base0A` (yellow) downloads
in progress, `base09` (orange) the focused border.

The schemes ship inside the package as one JSON file
(`src/ytm/data/base16.json`, MIT, from tinted-theming), so pip and Nix installs
get the same 303 and starting the app parses no YAML. To refresh it from a newer
copy of the schemes:

```bash
python src/ytm/base16.py path/to/schemes/base16 src/ytm/data/base16.json   # needs pyyaml
```

`YTM_BASE16_JSON` (a built file) or `YTM_BASE16_DIR` (a folder of YAML) override
the bundled set.

### Playlists

The Playlists tab lists **All downloads** — every track that has audio on disk,
so it is what plays offline — followed by every synced playlist. Arrowing
through them loads nothing; `enter` opens one and moves the focus to its tracks.

### Playing a track

`enter` on a track cuts off whatever is playing and starts that track straight
away. A downloaded track plays at once; anything else streams — mpv resolves
the YouTube URL through yt-dlp. Enter never downloads anything; `d` does.

Streams take a while to start: measured in December 2026, about 9 to 15 seconds
to first audio. It is the same pre-roll ad window that sets the pace of
downloads (see below), and there is no legitimate way around it. A stream that
has not started after 25 seconds gets a warning. Downloaded tracks are unaffected,
which is the main reason to press `d` on the playlists you play often.

If you press `d` on a track whose stream is still stuck, whichever finishes
first wins: once the download completes, the file takes the stream's place in
the queue and plays.

Now and then YouTube answers a connection with *"Sign in to confirm you're not
a bot"*. When a stream fails to load like that, or a download gets the error,
ytm retries once with the session from `ytm auth login` and uses it for every
stream and download from then on; it remembers for 12 hours, so the next start
does not have to fail once first. The cookie is
handed to yt-dlp as `~/.config/ytm-cli/cookies.txt`, readable only by you and
deleted by `ytm auth logout`. Signed out, the app tells you to log in instead.

This is why `yt-dlp` is on the wrapper's `PATH`: mpv's `ytdl_hook` shells out to
the binary, and streaming silently fails without it.

mpv's own `insert-next-play` is not used for this, because like `append-play` it
only starts playback when nothing is playing; the player inserts the track next
and then forces `playlist-next`.

### Lyrics

The Lyrics tab shows the words of the song that is playing, from the same
licensed sources YouTube Music uses (LyricFind, Musixmatch). When they come with
timings, the line being sung lights up and stays centred, and **clicking a line
jumps the song to it**. Untimed lyrics are shown as plain text, marked "not
synced".

Lyrics are fetched signed out on purpose: timed lyrics come through YouTube's
mobile client, which answers the browser-cookie login with HTTP 400. They need
no account anyway. Each song is looked up once and cached under
`$XDG_DATA_HOME/ytm-cli/lyrics/`, including "this song has none"; a failed lookup
is retried after 30 seconds rather than on every refresh.

### Downloading

`d` fetches what is selected, eight tracks at a time, and each row shows its
percentage inline while it runs:

```
○ Mortals                     not downloaded
↓ Mortals [25%]               downloading
● Mortals                     on disk
```

`x` is the reverse. Tracks already on disk are skipped by `d`, so pressing it
again on a playlist only fetches what is still missing.

Where the time goes, measured: the transfer itself is near instant (tens of
MB/s). Each track costs about eight seconds mostly because YouTube attaches a
pre-roll ad to the player response and its audio URL only becomes valid once
that ad could have been skipped; downloading sooner just gets a 403, so yt-dlp
waits. That wait is idle time rather than bandwidth, which is why downloads run
in parallel: eight at once fetched 84MB in 22 seconds. Starts are spaced 0.4s
apart and HTTP errors back off exponentially, so a batch does not trip
YouTube's rate limiting.

### Performance

The library runs to thousands of tracks, so:

- lists are `OptionList`s, which draw lines instead of mounting a widget per row
  (moving through a list of 1156 tracks costs about 0.4ms per step);
- mpv is polled off the UI thread, with every property fetched in one socket
  round trip;
- library reads come from an in-memory cache that is dropped on every write, and
  rendered covers are cached too.

## Settings (`ctrl+s`)

`ctrl+s` opens settings; the command palette is off. It holds:

- **Download folder** — where new downloads go. Files already downloaded keep
  playing from where they are, because the library stores absolute paths.
- **Transparent background** — a switch, applied at once and remembered. The
  app stops painting its own background and leaves the terminal's showing, so a
  translucent terminal (kitty's `background_opacity`, a blurred compositor
  window) stays see-through behind the player. Text, borders, highlights, the
  seek bar and the album art keep the theme's colours; it works with any of the
  themes. Under the hood Textual is told not to turn the terminal's default
  colour into a solid one (`ansi_color`), and the main widgets paint
  `ansi_default`.
- **Clear all downloads** — deletes every downloaded file.
- **Reset everything** — back to a fresh install: downloads, library, artwork,
  settings and login.

Both destructive buttons ask twice: the first press explains, the second does it.

## Syncing

`s` imports your liked songs and every library playlist, with a progress bar
along the bottom going from 0 to 100% and naming the playlist it is on. Nothing
syncs automatically at startup.

Sync imports metadata only; audio arrives by playing or by `d`.

The login cookie expires after weeks to months. When a sync fails, the player
checks the account, and if the session is the problem it says so and asks for
`ytm auth login` with a fresh cookie, rather than showing the raw error. A
cookie copied from a private window, closed without signing out, tends to last
longest, since no browser keeps rotating it.

## Account

Search, streaming and playback work anonymously. Your own playlists and likes
need a login:

```bash
ytm auth login                      # prompts for the cookie
ytm auth login --cookie-file ck.txt # or read it from a file
echo "$COOKIE" | ytm auth login     # or pipe it in
ytm auth logout
```

### Getting the cookie

With music.youtube.com open and signed in: **F12 → Network**, click a **POST** to
`/youtubei/v1/browse`, and copy its **Cookie** request header. Paste the whole
value (a leading `Cookie: ` is stripped for you).

It has to be a POST to the `youtubei` API, not a static asset or the page itself.
The cookie must contain `__Secure-3PAPISID` — that is the value the
`SAPISIDHASH` authorization header is derived from, and login is refused without
it.

Two things worth knowing:

- ytmusicapi only treats stored headers as browser auth when they carry an
  `authorization` header containing `SAPISIDHASH`, so `login_cookie` derives one
  from the cookie. Its timestamp is recomputed on every request, so it does not
  go stale; the cookie itself does, eventually.
- Login is verified against the API before it is saved. A cookie that parses but
  is not signed in gets rejected and nothing is written, so a stored login never
  claims to work when it does not.

## A note on rendering

YouTube titles routinely contain square brackets — `Song [Metal Version]`, and
unbalanced ones like `Hometown[Slowed + Reverb[Sad version`. Textual parses
those as markup tags and raises `MarkupError`, so every dynamic string in the
interface is built with `Content`, which styles spans without parsing markup at
all. Do not interpolate a title into a markup string.
