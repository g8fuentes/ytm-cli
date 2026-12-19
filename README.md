# ytm-cli

A keyboard-driven YouTube Music player for the terminal.

```bash
nix run github:g8fuentes/ytm-cli
```

## How it works

- **ytmusicapi** for search and account data (playlists, liked songs)
- **mpv** runs as a daemon, driven over its JSON IPC socket, and dies with the app
- **yt-dlp** both streams (through mpv's `ytdl_hook`) and downloads for offline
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
 Playlists   Queue (12)
┌ playlists ───────┐┌ Car Music (119) ─────────────────────────────────┐
│ All downloads    ││ ● Blue in Green — Miles Davis                    │
│ Car Music        ││ ↓ So What [25%] — Miles Davis                    │
│ Liked Music      ││ ○ Blue Train — John Coltrane                     │
└──────────────────┘└──────────────────────────────────────────────────┘
 ┌────────┐
 │        │  ▶  Miles Davis — Blue in Green                 1:12 / 5:37
 │ cover  │     track 3 of 12   ·   volume 60
 │        │
 │        │  ████████████████████████████████████████████████████████████
 └────────┘  ████████████████████████████████████████████████████████████
```

Nothing sits along the top: press **`?`** for a floating list of every key, and
**`esc`** to close it.

**Playlists** and **Queue** are two tabs; `tab` switches between them. The list
that has the focus gets a coloured border, the others a grey one.

The player takes the bottom fifth of the screen: the album cover, `Artist —
Title`, and a thick seek bar. It is redrawn twice a second from mpv itself, so it
stays right no matter what changed the state.

The cover is drawn with the terminal's own image protocol (kitty graphics, or
sixel) at full resolution, and only falls back to coloured half-blocks on a
terminal with neither. It comes from the video's thumbnail, trimmed of its black
bars to the square cover, and is cached under `$XDG_DATA_HOME/ytm-cli/art/`.

| key | does |
| --- | --- |
| `?` | show every key; `esc` closes it |
| `tab` | switch between the Playlists and Queue tabs |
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
| `+` / `-` | volume |
| `l` | play Liked Music |
| `s` | sync playlists from your account |
| `/` | search YouTube Music (`esc` cancels) |
| `ctrl+s` | settings |
| `ctrl+t` | themes |
| `q` | quit, which stops the music too |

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

The Nix build converts the scheme YAML into one JSON file once, so starting the
app parses no YAML; from a checkout, `nix develop` points `YTM_BASE16_DIR` at
the YAML instead.

### Playlists

The Playlists tab lists **All downloads** — every track that has audio on disk,
so it is what plays offline — followed by every synced playlist. Arrowing
through them loads nothing; `enter` opens one and moves the focus to its tracks.

### Playing a track

`enter` on a track cuts off whatever is playing and starts that track straight
away. A downloaded track plays at once; anything else streams — mpv resolves
the YouTube URL through yt-dlp, about two seconds to first audio — and is
downloaded in the background at the same time, so next time it is local.

This is why `yt-dlp` is on the wrapper's `PATH`: mpv's `ytdl_hook` shells out to
the binary, and streaming silently fails without it.

mpv's own `insert-next-play` is not used for this, because like `append-play` it
only starts playback when nothing is playing; the player inserts the track next
and then forces `playlist-next`.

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
- **Clear all downloads** — deletes every downloaded file.
- **Reset everything** — back to a fresh install: downloads, library, artwork,
  settings and login.

Both destructive buttons ask twice: the first press explains, the second does it.

## Syncing

`s` imports your liked songs and every library playlist, with a progress bar
along the bottom going from 0 to 100% and naming the playlist it is on. Nothing
syncs automatically at startup.

Sync imports metadata only; audio arrives by playing or by `d`.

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
