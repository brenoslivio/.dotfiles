{ pkgs }:
pkgs.stdenvNoCC.mkDerivation {
  pname = "dotfiles-update";
  version = "1";
  src = pkgs.lib.fileset.toSource {
    root = ./.;
    fileset = pkgs.lib.fileset.unions [ ./update.py ./build_report.py ./vps_update.py ./storage.py ./maintenance.py ];
  };
  dontUnpack = true;
  nativeBuildInputs = [ pkgs.makeWrapper ];
  installPhase = ''
    mkdir -p "$out/libexec" "$out/bin"
    cp "$src/update.py" "$out/libexec/update.py"
    cp "$src"/{build_report,vps_update,storage,maintenance}.py "$out/libexec/"
    chmod +x "$out/libexec/update.py"
    substituteInPlace "$out/libexec/update.py" \
      --replace-fail '#!/usr/bin/env python3' '#!${pkgs.python3}/bin/python3'
    makeWrapper "$out/libexec/update.py" "$out/bin/dotfiles-update" \
      --prefix PATH : ${pkgs.lib.makeBinPath [ pkgs.git pkgs.gh pkgs.nix pkgs.systemd pkgs.nixos-rebuild pkgs.openssh pkgs.libnotify ]}
    makeWrapper "${pkgs.python3}/bin/python3" "$out/bin/dotfiles-clean" \
      --add-flags "$out/libexec/storage.py" \
      --prefix PATH : ${pkgs.lib.makeBinPath [ pkgs.nix pkgs.systemd pkgs.libnotify ]}
  '';
}
