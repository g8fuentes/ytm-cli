# ytm-cli

A keyboard-driven YouTube Music player for the terminal.

## How it works

- **ytmusicapi** for search and account data (playlists, liked songs)
- **mpv** runs as a background daemon, driven over its JSON IPC socket
- **yt-dlp** both streams (through mpv's `ytdl_hook`) and downloads for offline
- **textual** draws the interface

Downloads land in `$XDG_DATA_HOME/ytm-cli/music/`, with a SQLite library in
`$XDG_DATA_HOME/ytm-cli/library.db`. The mpv socket lives in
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
  space play/pause   n next   b prev   l liked   a queue   d download
  x undownload   c clear   s sync   ^s settings   / search   q quit
┌ playlists ─────┬ Liked Music (199) ───────────┬ queue (12) ───────────────┐
│  All downloads │ ● Blue in Green — Miles      │ ▶ Maboroshi               │
│  Car Music     │ ↓ So What [25%] — Miles      │ 2. So What                │
│ >Liked Music   │ ○ Blue Train — Coltrane      │ 3. Blue Train             │
└────────────────┴──────────────────────────────┴───────────────────────────┘
 syncing Car Music               ▊▊▊▊▊▊▊▊▊▊▊▊▊▊▊▊░░░░░░░░░░░░░░░░░░░░░  66%
┌──────────┐
│ ▞▞▞▞▞▞▞▞ │  ▶  SIZE-S — Maboroshi (Original Mix)           1:12 / 3:40
│ ▞▞ art ▞ │
│ ▞▞▞▞▞▞▞▞ │  ━━━━━━━━━━━━━━╸──────────────────────   3/12   vol 60
└──────────┘
```

Hotkeys sit along the top with room to breathe; the player takes the bottom
fifth of the screen and shows the album art beside `Artist — Title` and the seek
bar. It is redrawn twice a second from mpv itself, so it stays right no matter
what changed the state. The sync bar only appears while syncing.

The left pane lists **All downloads** plus every synced playlist. Arrowing
through them loads nothing; `enter` opens one into the tracks pane and moves the
focus there, and `ctrl+p` plays whatever is open from end to end.

Library reads are cached in memory and dropped on any write, so repainting the
panes and the queue never re-queries SQLite.

Art comes from the video's thumbnail, cached under `$XDG_DATA_HOME/ytm-cli/art/`
and drawn with half-block pixels, so it needs no image protocol from the
terminal.

| key | does |
| --- | --- |
| `←` `→` | move between the playlists, tracks and queue panes |
| `↑` `↓` | move within a pane |
| `enter` | **tracks:** stream it now. **playlists:** open it. **queue:** jump to that entry |
| `ctrl+p` | play the open playlist from end to end |
| `a` | add the selected track to the end of the queue |
| `d` | download — **tracks:** the selected one. **playlists:** all of it |
| `x` | undownload — **tracks:** the selected one. **playlists:** all of it |
| `c` | clear the queue |
| `ctrl+s` | settings |
| `space` | play/pause |
| `n` / `b` | next / previous track |
| `+` / `-` | volume |
| `l` | play Liked Music |
| `s` | sync everything again |
| `/` | search YouTube Music (`esc` cancels) |
| `q` | quit (the player keeps running in the background) |

### Playback starts immediately

`enter` on a track never waits for a download. It hands mpv the YouTube URL,
which mpv resolves through yt-dlp and starts streaming — about two seconds to
first audio. The track is inserted right after whatever is playing, so it
becomes the next thing you hear.

This is why `yt-dlp` is on the wrapper's `PATH`: mpv's `ytdl_hook` shells out to
the binary, and streaming silently fails without it.

Streaming depends on YouTube answering yt-dlp, and after a burst of requests it
sometimes stops doing so for a while. When a stream has not started after eight
seconds the player says so instead of sitting on "Nothing playing"; cached
tracks are unaffected, which is the other reason playlists cache themselves.

### Downloading is always on request

Nothing downloads on its own. `d` fetches what is selected — one track from the
tracks pane, or a whole playlist from the playlists pane, four at a time — and
each row shows its percentage inline while it runs:

```
○ Mortals                     not downloaded
↓ Mortals [25%]               downloading
● Mortals                     on disk
```

`x` is the reverse: it deletes the selected track's file, or every downloaded
file in the selected playlist. Tracks already on disk are skipped by `d`, so
pressing it again on a playlist only fetches what is still missing.

## Settings (`ctrl+s`)

`ctrl+s` opens settings; the command palette is off, so this replaces `ctrl+p`.
It holds:

- **Download folder** — where new downloads go. Files already downloaded keep
  playing from where they are, because the library stores absolute paths.
- **Clear all downloads** — deletes every downloaded file.
- **Reset everything** — back to a fresh install: downloads, library, artwork,
  settings and login.

Both destructive buttons ask twice: the first press explains, the second does it.

### Syncing

`s` imports your liked songs and every library playlist, with a progress bar
along the bottom going from 0 to 100% and naming the playlist it is on. Nothing
syncs automatically at startup.

Sync imports metadata only; audio arrives by streaming on demand, or by `d`.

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
interface is built with `Content.assemble`, which styles spans without parsing
markup at all. Do not interpolate a title into a markup string.
