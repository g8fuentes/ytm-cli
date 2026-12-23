{
  lib,
  python3,
  makeWrapper,
  mpv,
  ffmpeg,
  yt-dlp,
  libnotify,
  stdenv,
}:

python3.pkgs.buildPythonApplication {
  pname = "ytm-cli";
  version = "0.1.0";
  pyproject = true;

  src = ./.;

  build-system = with python3.pkgs; [ setuptools ];

  # spelled out: inside `with python3.pkgs`, a bare `yt-dlp` would still resolve
  # to this function's argument (the application), not the Python library
  dependencies = [
    python3.pkgs.ytmusicapi
    python3.pkgs.yt-dlp
    python3.pkgs.typer
    python3.pkgs.rich
    python3.pkgs.textual
    python3.pkgs.textual-image
    python3.pkgs.pillow
    python3.pkgs.requests
  ]
  # Bluetooth buttons and media keys, which arrive over D-Bus
  ++ lib.optional stdenv.isLinux python3.pkgs.dbus-fast;

  nativeBuildInputs = [ makeWrapper ];

  # External binaries used at runtime: mpv plays, ffmpeg converts downloads, and
  # mpv's ytdl_hook shells out to the yt-dlp *binary* to stream straight from
  # YouTube -- without it on PATH, streaming fails.
  postFixup = ''
    wrapProgram $out/bin/ytm \
      --prefix PATH : ${
        lib.makeBinPath ([ mpv ffmpeg yt-dlp ] ++ lib.optional stdenv.isLinux libnotify)
      }
  '';

  pythonImportsCheck = [ "ytm" ];

  meta = {
    description = "Keyboard-driven YouTube Music player for the terminal";
    mainProgram = "ytm";
    license = lib.licenses.mit;
    platforms = lib.platforms.unix;
  };
}
