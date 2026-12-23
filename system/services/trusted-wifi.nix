{ lib, pkgs, ... }:
let
  refresh = pkgs.writeShellApplication {
    name = "ahimsa-lan";
    runtimeInputs = [ pkgs.systemd pkgs.nftables ];
    text = ''
      exec ${pkgs.python3}/bin/python3 ${../../scripts/trusted_wifi.py} "$@"
    '';
  };
in {
  networking.nftables.enable = true;
  networking.nftables.tables.nixos-fw.content = lib.mkBefore ''
    set ahimsa_lan {
      type ifname
      flags timeout
    }
  '';
  networking.firewall = {
    enable = true;
    # KDE Connect and Steam only. Never grant blanket trust to a Wi-Fi device.
    extraInputRules = ''
      iifname @ahimsa_lan tcp dport { 1714-1764, 27015, 27036, 27037, 27040 } accept
      iifname @ahimsa_lan udp dport { 1714-1764, 10400, 10401, 27015, 27031-27036 } accept
    '';
  };
  networking.networkmanager.dispatcherScripts = map (type: {
    inherit type;
    source = lib.getExe refresh;
  }) [ "basic" "pre-up" "pre-down" ];

  # Expiring entries fail closed if events are missed or NM stops.
  systemd.services.ahimsa-lan = {
    after = [ "NetworkManager.service" "nftables.service" ];
    serviceConfig = { Type = "oneshot"; ExecStart = lib.getExe refresh; };
  };
  systemd.timers.ahimsa-lan = {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnBootSec = "5s"; OnUnitActiveSec = "20s"; AccuracySec = "1s"; };
  };
}
