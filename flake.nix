{
  description = "ytm-cli: a keyboard-driven YouTube Music player for the terminal";

  inputs.nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";

  outputs =
    { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
        "x86_64-darwin"
        "aarch64-darwin"
      ];
      forEachSystem = nixpkgs.lib.genAttrs systems;
    in
    {
      packages = forEachSystem (
        system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
        in
        rec {
          ytm-cli = pkgs.callPackage ./default.nix { };
          default = ytm-cli;
        }
      );

      overlays.default = _final: prev: {
        ytm-cli = prev.callPackage ./default.nix { };
      };

      devShells = forEachSystem (
        system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
        in
        {
          default = pkgs.mkShell {
            packages = [
              (pkgs.python3.withPackages (ps: [
                ps.ytmusicapi
                ps.yt-dlp
                ps.typer
                ps.rich
                ps.textual
                ps.textual-image
                ps.pillow
                ps.requests
                ps.pyyaml
              ]))
              pkgs.mpv
              pkgs.ffmpeg
              pkgs.yt-dlp
            ];
            # from a checkout the themes are read straight from the YAML
            YTM_BASE16_DIR = "${pkgs.base16-schemes}/share/themes";
          };
        }
      );
    };
}
