{ inputs, lib, pkgs, ... }:
let
  bootCheck = pkgs.writeShellApplication {
    name = "dotfiles-check-boot";
    runtimeInputs = [ pkgs.coreutils pkgs.util-linux pkgs.openssl ];
    text = builtins.readFile ../../scripts/boot-check.sh;
  };
in {
  imports = [ inputs.lanzaboote.nixosModules.lanzaboote ];

  # Sign the ESP locally. Production keys never enter the Nix store.
  boot.loader.systemd-boot.enable = lib.mkForce false;
  boot.lanzaboote = {
    enable = true;
    pkiBundle = "/var/lib/sbctl";
    configurationLimit = 3;
    allowUnsigned = false;
  };
  environment.systemPackages = [ pkgs.sbctl bootCheck ];
  system.preSwitchChecks.signingKeys = ''
    case "$2" in
      boot|switch) ${lib.getExe bootCheck} "$1" ;;
    esac
  '';
}
