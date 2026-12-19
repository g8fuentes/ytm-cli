{
  lib,
  python3,
  makeWrapper,
  mpv,
  ffmpeg,
  yt-dlp,
}:

python3.pkgs.buildPythonApplication {
  pname = "ytm-cli";
  version = "0.1.0";
  pyproject = true;

  src = ./.;

  build-system = with python3.pkgs; [ setuptools ];

  dependencies = with python3.pkgs; [
    ytmusicapi
    yt-dlp
    typer
    rich
    textual
    textual-image
    pillow
    requests
  ];

  nativeBuildInputs = [ makeWrapper ];

  # External binaries used at runtime: mpv plays, ffmpeg converts downloads, and
  # mpv's ytdl_hook shells out to the yt-dlp *binary* to stream straight from
  # YouTube -- without it on PATH, streaming fails.
  postFixup = ''
    wrapProgram $out/bin/ytm \
      --prefix PATH : ${lib.makeBinPath [ mpv ffmpeg yt-dlp ]}
  '';

  pythonImportsCheck = [ "ytm" ];

  meta = {
    description = "CLI client for YouTube Music: search, download and play";
    mainProgram = "ytm";
    license = lib.licenses.mit;
    platforms = lib.platforms.unix;
  };
}
