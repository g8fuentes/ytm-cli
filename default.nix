{
  lib,
  python3,
  makeWrapper,
  mpv,
  ffmpeg,
  yt-dlp,
  base16-schemes,
  libnotify,
  stdenv,
}:

let
  # only used at build time, to turn the scheme YAML into one JSON file
  buildPython = python3.withPackages (ps: [ ps.pyyaml ]);
in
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
  ];

  nativeBuildInputs = [ makeWrapper ];

  # every tinted-theming base16 scheme, parsed once here rather than on every start
  postInstall = ''
    mkdir -p $out/share/ytm-cli
    ${buildPython}/bin/python3 src/ytm/base16.py \
      ${base16-schemes}/share/themes $out/share/ytm-cli/base16.json
  '';

  # External binaries used at runtime: mpv plays, ffmpeg converts downloads, and
  # mpv's ytdl_hook shells out to the yt-dlp *binary* to stream straight from
  # YouTube -- without it on PATH, streaming fails.
  postFixup = ''
    wrapProgram $out/bin/ytm \
      --prefix PATH : ${
        lib.makeBinPath ([ mpv ffmpeg yt-dlp ] ++ lib.optional stdenv.isLinux libnotify)
      } \
      --set-default YTM_BASE16_JSON $out/share/ytm-cli/base16.json
  '';

  pythonImportsCheck = [ "ytm" ];

  meta = {
    description = "Keyboard-driven YouTube Music player for the terminal";
    mainProgram = "ytm";
    license = lib.licenses.mit;
    platforms = lib.platforms.unix;
  };
}
