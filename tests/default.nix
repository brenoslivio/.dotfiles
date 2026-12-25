{ pkgs, home, vmModules, vmSpecialArgs, vps, vpsModules, vpsSpecialArgs }:
let
  python = pkgs.python3.withPackages (p: [ p.json5 ]);
in {
  vps-install = vps.config.system.build.installTest;
  vps-config = vps.pkgs.runCommand "vps-config-checks" {
    nativeBuildInputs = [ vps.config.services.caddy.package vps.pkgs.python3 ];
  } ''
    export XDG_DATA_HOME="$TMPDIR/data"
    export XDG_CONFIG_HOME="$TMPDIR/config"
    # Validate the virtual hosts with writable access logs in the sandbox.
    sed "s|/var/log/caddy/|$TMPDIR/|g" ${vps.config.services.caddy.configFile} > Caddyfile
    caddy validate --adapter caddyfile --config Caddyfile
    python - <<'PY'
    import json
    cfg = json.loads(${builtins.toJSON (builtins.toJSON {
      ports = vps.config.networking.firewall.allowedTCPPorts;
      ssh = vps.config.services.openssh.settings;
      cloud = {
        inherit (vps.config.services.nextcloud) https configureRedis;
        inherit (vps.config.services.nextcloud.settings) trusted_domains trusted_proxies;
        db = vps.config.services.nextcloud.config.dbtype;
        listen = map (socket: { inherit (socket) addr port; })
          vps.config.services.nginx.virtualHosts."cloud.breno.science".listen;
      };
      interfaces = vps.config.services.media-stack.jellyfinLanInterfaces;
      requires = vps.config.systemd.services.caddy.requires;
      wants = vps.config.systemd.services.caddy.wants;
      sharedPackages = builtins.all (name: vps.pkgs.${name}.outPath == pkgs.${name}.outPath)
        [ "jellyfin" "jellyfin-web" "seerr" "radarr" "sonarr" "lidarr" "bazarr" ];
    })})
    assert sorted(cfg['ports']) == [22, 80, 443]
    cloud = cfg['cloud']
    assert cloud['https'] and cloud['configureRedis'] and cloud['db'] == 'pgsql'
    assert cloud['trusted_domains'] == ['cloud.breno.science']
    assert cloud['trusted_proxies'] == ['127.0.0.1']
    assert cloud['listen'] == [{'addr': '127.0.0.1', 'port': 8081}]
    assert not cfg['interfaces']
    assert not cfg['ssh']['PasswordAuthentication']
    assert not cfg['ssh']['KbdInteractiveAuthentication']
    assert cfg['ssh']['PermitRootLogin'] == 'prohibit-password'
    assert 'media-stack-setup.service' in cfg['wants']
    assert 'media-stack-setup.service' not in cfg['requires']
    assert cfg['sharedPackages'], 'Both hosts must use the same pinned media packages'
    PY
    touch "$out"
  '';
  media-vpn-vm = import ./media-vpn.nix { inherit pkgs; };
  notifications = pkgs.runCommand "quickshell-notification-checks" {
    nativeBuildInputs = [ pkgs.dbus pkgs.sway pkgs.quickshell pkgs.libnotify ];
    LC_ALL = "C.UTF-8";
    FONTCONFIG_FILE = pkgs.makeFontsConf { fontDirectories = [ pkgs.inter ]; };
  } ''
    dbus-run-session --config-file=${pkgs.dbus}/share/dbus-1/session.conf -- bash ${./notifications.sh} ${(import ../modules/quickshell/package.nix { inherit pkgs; }).ui} ${./NotificationFixture.qml}
    touch "$out"
  '';
  vps-vm = import ./vps-vm.nix { inherit vps vpsModules vpsSpecialArgs; };
  generated-config = pkgs.runCommand "generated-config-checks" {
    nativeBuildInputs = [ python pkgs.bash pkgs.fish pkgs.lua pkgs.desktop-file-utils pkgs.hyprland ];
  } ''
    export HOME="$TMPDIR/home"
    mkdir -p "$HOME"
    cp -rs ${home.config.home-files}/. "$HOME/"
    export XDG_RUNTIME_DIR="$TMPDIR/runtime"
    mkdir -m700 "$XDG_RUNTIME_DIR"
    python ${./generated_config.py} ${home.config.home-files} ${(import ../modules/quickshell/package.nix { inherit pkgs; }).ui}
    fish --no-config --no-execute ${home.config.home-files}/.config/fish/config.fish
    luac -p ${home.config.home-files}/.config/hypr/hyprland.lua
    Hyprland --verify-config --config ${home.config.home-files}/.config/hypr/hyprland.lua
    touch "$out"
  '';

  updater = pkgs.runCommand "updater-checks" {
    nativeBuildInputs = [ pkgs.python3 pkgs.git pkgs.bash pkgs.shellcheck pkgs.actionlint ];
  } ''
    cp -R ${../scripts} scripts
    cp -R ${./.} tests
    mkdir -p modules/quickshell modules/hypr
    cp ${../modules/quickshell/hardware.py} modules/quickshell/hardware.py
    cp ${../modules/hypr/night_light.py} modules/hypr/night_light.py
    cp ${../modules/hypr/night-light.json} modules/hypr/night-light.json
    cp ${../modules/quickshell/capture.py} modules/quickshell/capture.py
    cp ${../modules/quickshell/clock.py} modules/quickshell/clock.py
    cp ${../modules/quickshell/weather.py} modules/quickshell/weather.py
    cp ${../modules/quickshell/street_search.py} modules/quickshell/street_search.py
    cp -R ${../.github} .github
    chmod -R u+w scripts tests .github
    export HOME="$TMPDIR/home"
    mkdir -p "$HOME"
    export PYTHONTZPATH=${pkgs.tzdata}/share/zoneinfo
    python -m unittest discover -s tests -p 'test_*.py' -v
    shellcheck scripts/*.sh
    actionlint -shellcheck="" .github/workflows/*.yml
    touch "$out"
  '';

  ahimsa-vm = pkgs.testers.runNixOSTest {
    name = "ahimsa-smoke";
    globalTimeout = 900;
    node.pkgs = pkgs.lib.mkForce null;
    node.specialArgs = vmSpecialArgs;
    nodes.machine = { lib, ... }: {
      imports = vmModules;
      # No physical host module: the test framework supplies virtual disks/boot.
      networking.hostName = "ahimsa";
      boot.loader.systemd-boot.enable = lib.mkForce false;
      boot.loader.efi.canTouchEfiVariables = lib.mkForce false;
      # Leave room for the home profile and rootless Podman's first database transaction.
      virtualisation = { memorySize = 4096; cores = 2; diskSize = 4096; };
      users.users.brenoslivio.password = "test-only";
      # Existing folders used to trigger a GVfs write before the user logged in.
      systemd.tmpfiles.rules = [ "d /home/brenoslivio/Documents 0755 brenoslivio users -" ];
      # Console test has no graphical session or personal network credentials.
      services.displayManager.sddm.enable = lib.mkForce false;
      services.xserver.enable = lib.mkForce false;
      systemd.services.NetworkManager-wait-online.enable = lib.mkForce false;
      networking.networkmanager.ensureProfiles.profiles = lib.mkForce {};
      nix.gc.automatic = lib.mkForce false;
      environment.etc."storage_vm.py".source = ./storage_vm.py;
      home-manager.users.brenoslivio.systemd.user.timers.dotfiles-update-check.Install.WantedBy = lib.mkForce [];
    };
    testScript = ''
      start_all()
      machine.wait_for_unit("multi-user.target")
      machine.succeed("test -d /home/brenoslivio/Documents")
      machine.wait_for_unit("home-manager-brenoslivio.service")
      machine.wait_for_unit("NetworkManager.service")
      machine.wait_for_unit("dbus.service")
      machine.wait_for_unit("cups.socket")
      machine.wait_for_unit("getty@tty1.service")
      machine.wait_until_tty_matches("1", "login: ")
      machine.send_chars("brenoslivio\n")
      machine.wait_until_tty_matches("1", "Password:")
      machine.send_chars("test-only\n")
      machine.wait_until_succeeds("pgrep -u brenoslivio fish")
      uid = machine.succeed("id -u brenoslivio").strip()
      machine.wait_for_unit(f"user@{uid}.service")
      machine.succeed("test -f /home/brenoslivio/.config/systemd/user/quickshell-panel.service")
      machine.succeed("test -f /home/brenoslivio/.config/hypr/hyprland.lua")
      machine.succeed("test -f /home/brenoslivio/.config/containers/containers.conf")
      machine.succeed("su - brenoslivio -c 'git --version'")
      machine.succeed("su - brenoslivio -c 'podman info --format json'")
      machine.succeed("su - brenoslivio -c 'dotfiles-update status'")
      machine.succeed(f"su - brenoslivio -c 'env XDG_RUNTIME_DIR=/run/user/{uid} systemctl --user start pipewire.service wireplumber.service'")
      machine.succeed(f"su - brenoslivio -c 'env XDG_RUNTIME_DIR=/run/user/{uid} systemctl --user is-active pipewire.service wireplumber.service'")
      with subtest("Storage checks on a small disposable filesystem"):
          machine.succeed("systemctl is-active dotfiles-verify.timer")
          machine.succeed("mkdir /run/storage-test && mount -t tmpfs -o size=64M tmpfs /run/storage-test")
          machine.succeed("${pkgs.python3}/bin/python3 /etc/storage_vm.py ${(import ../scripts/updater-package.nix { inherit pkgs; })}/libexec")
          machine.succeed("umount /run/storage-test")
      with subtest("Temporary LAN policy on IPv4 and IPv6"):
          machine.fail("systemctl is-active syncplay.service")
          machine.succeed("systemctl stop ahimsa-lan.timer")
          machine.succeed("ip netns add guest; ip link add lan0 type veth peer name client0 netns guest")
          machine.succeed("nmcli device set lan0 managed no; ip link set lan0 up; ip netns exec guest ip link set client0 up")
          machine.succeed("ip addr add 192.0.2.1/24 dev lan0; ip netns exec guest ip addr add 192.0.2.2/24 dev client0")
          machine.succeed("ip -6 addr add fd00:1234::1/64 dev lan0 nodad; ip netns exec guest ip -6 addr add fd00:1234::2/64 dev client0 nodad")
          machine.succeed("${pkgs.python3}/bin/python3 -m http.server 1716 --bind :: >/dev/null 2>&1 &")
          machine.wait_until_succeeds("curl -sf http://127.0.0.1:1716/ >/dev/null")
          for addr in ["192.0.2.1", "[fd00:1234::1]"]:
              probe = f"ip netns exec guest curl -fs --connect-timeout 1 http://{addr}:1716/ >/dev/null"
              machine.fail(probe)
              machine.succeed("nft 'add element inet nixos-fw ahimsa_lan { \"lan0\" timeout 45s }'")
              machine.succeed(probe)
              machine.succeed("systemctl start ahimsa-lan.service")
              machine.fail(probe)
    '';
  };
}
