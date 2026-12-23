{ lib, pkgs, primaryUser, ... }:
let
  maintenance = action: "${pkgs.python3}/bin/python3 -I ${../../scripts/maintenance.py} ${action} ${primaryUser}";
in {
  services.journald.settings.Journal.SystemMaxUse = "500M";
  nix.settings = {
    min-free = 10 * 1024 * 1024 * 1024;
    max-free = 20 * 1024 * 1024 * 1024;
  };

  systemd.tmpfiles.rules = [
    "f /run/dotfiles-maintenance.lock 0644 root root -"
    "d /var/lib/dotfiles 0755 root root -"
  ];
  nix.gc = {
    automatic = true;
    dates = "daily";
    persistent = true;
  };
  systemd.services.nix-gc = {
    path = [ pkgs.nix pkgs.systemd ];
    script = lib.mkForce "exec ${maintenance "collect"}";
  };

  systemd.services.dotfiles-verify = {
    description = "Verify the booted laptop generation during desktop use";
    path = [ pkgs.nix pkgs.systemd ];
    serviceConfig = {
      Type = "oneshot";
      ExecStart = maintenance "verify";
    };
  };
  systemd.timers.dotfiles-verify = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnBootSec = "1min"; OnUnitActiveSec = "5min"; AccuracySec = "5s"; };
  };
}
