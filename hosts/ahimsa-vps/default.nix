{ lib, ... }:
let
  adminKey = lib.trim (builtins.readFile ../../config/vps-admin-key.pub);
in {
  imports = [ ./hardware.nix ./services.nix ];

  boot.loader.systemd-boot = {
    enable = true;
    configurationLimit = 10;
  };
  boot.kernelParams = [ "console=tty1" "console=ttyS0,115200n8" ];

  networking = {
    hostName = "ahimsa-vps";
    useNetworkd = true;
    useDHCP = false;
    nameservers = [ "46.38.252.230" "46.38.225.230" "2a03:4000:0:1::e1e6" ];
  };
  systemd.network.networks."10-uplink" = {
    matchConfig.MACAddress = "8a:7f:ba:7f:d4:d8";
    networkConfig = {
      DHCP = "no";
      IPv6AcceptRA = false;
    };
    address = [
      "62.83.194.53/22"
      "2a03:4000:28:1b4a:887f:baff:fe7f:d4d8/64"
    ];
    routes = [
      { Gateway = "62.83.192.1"; GatewayOnLink = true; }
      { Gateway = "fe80::1"; GatewayOnLink = true; }
    ];
    linkConfig.RequiredForOnline = "routable";
  };

  services.qemuGuest.enable = true;
  services.fstrim.enable = true;
  users.users.root.openssh.authorizedKeys.keys = [ adminKey ];
  system.stateVersion = "26.11";

  # Exercise the installed OS without starting public services or needing secrets.
  disko.tests = {
    extraConfig.disabledModules = [ ./services.nix ];
    extraChecks = ''
      machine.wait_for_unit("sshd.service")
      machine.succeed("test $(hostname) = ahimsa-vps")
      machine.succeed("findmnt -M / -t ext4", "findmnt -M /boot -t vfat")
      machine.wait_for_unit("dev-mapper-swapfile.swap")
      machine.succeed("test -b /dev/mapper/swapfile && test ! -e /dev/zram0")
      for param, expected in {"enabled": "Y", "compressor": "lz4", "max_pool_percent": "20", "shrinker_enabled": "Y"}.items():
          assert machine.succeed(f"cat /sys/module/zswap/parameters/{param}").strip() == expected
      machine.succeed("grep -Fx '${adminKey}' /etc/ssh/authorized_keys.d/root")
      settings = machine.succeed("sshd -T -f /etc/ssh/sshd_config").lower().splitlines()
      assert "pubkeyauthentication yes" in settings
      assert "passwordauthentication no" in settings
      assert "kbdinteractiveauthentication no" in settings
      assert "permitrootlogin prohibit-password" in settings
    '';
  };
}
