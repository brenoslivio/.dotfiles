{ vps, vpsModules, vpsSpecialArgs }:
vps.pkgs.testers.runNixOSTest {
  name = "vps-smoke";
  globalTimeout = 900;
  node.pkgs = vps.pkgs.lib.mkForce null;
  node.specialArgs = vpsSpecialArgs;
  nodes.machine = { lib, pkgs, ... }: {
    imports = vpsModules;
    boot.loader.systemd-boot.enable = lib.mkForce false;
    boot.loader.efi.canTouchEfiVariables = lib.mkForce false;
    # The test boots directly into its kernel; generate the GRUB menu without
    # installing a boot sector on its unpartitioned disposable filesystem.
    boot.loader.grub.device = lib.mkOverride 0 "nodev";
    boot.kernelParams = lib.mkForce [];
    system.switch.enable = true;
    systemd.network.networks."10-uplink" = lib.mkForce {};
    networking.useNetworkd = lib.mkForce false;
    networking.useDHCP = lib.mkForce false;
    disko.enableConfig = false;
    fileSystems = lib.mkForce {};
    virtualisation = { memorySize = 6144; cores = 2; diskSize = 4096; };
    # This recovery VM runs offline and cannot pull the editor images.
    services.ayakaleaf.enable = lib.mkForce false;
    services.media-stack.minFreeGiB = lib.mkForce 1;
    # This offline recovery test has no Proton credentials; media-vpn-vm tests
    # the enabled tunnel, DNS, forwarding and fail-closed behavior separately.
    services.media-stack.vpn.enable = lib.mkForce false;
    nix.gc.automatic = lib.mkForce false;
    services.caddy.virtualHosts."media.breno.science".extraConfig = lib.mkBefore "tls internal";
    services.caddy.virtualHosts."cloud.breno.science".extraConfig = lib.mkBefore "tls internal";
    services.media-stack.comet.enable = lib.mkForce false;
    services.media-stack.earlyPlaybackPilot = true;
    # Avoid external indexers/providers; exercise Jellyfin's real local API.
    systemd.services.media-stack-setup.serviceConfig.ExecStart = lib.mkForce (pkgs.writeShellScript "vm-media-setup" ''
      ${pkgs.python3}/bin/python3 - <<'PY'
      import importlib.util, json
      from pathlib import Path
      spec = importlib.util.spec_from_file_location('media', '${../scripts/media-stack.py}')
      module = importlib.util.module_from_spec(spec)
      spec.loader.exec_module(module)
      cfg = json.loads(Path('/etc/media-stack.json').read_text())
      credentials = json.loads(Path('/var/lib/media-stack/credentials.json').read_text())
      module.jellyfin(cfg, credentials)
      PY
    '');
  };
  testScript = ''
    import json, shlex
    start_all()
    machine.wait_for_unit("sshd.service")
    machine.wait_for_unit("media-stack-setup.service")
    for service in ["jellyfin", "seerr", "radarr", "sonarr", "lidarr", "prowlarr", "qbittorrent", "bazarr", "media-releases", "caddy"]:
        machine.wait_for_unit(service + ".service")
    machine.succeed("ss -lnt | grep '127.0.0.1:8096'")
    machine.wait_until_succeeds("curl --fail --cacert /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt --resolve media.breno.science:443:127.0.0.1 https://media.breno.science/System/Info/Public | jq -e '.StartupWizardCompleted'")
    machine.succeed("dotfiles-vps-control status | jq -e '.host == \"ahimsa-vps\"'")
    machine.succeed("dotfiles-vps-control health | jq -e '.server_id'")
    machine.wait_for_unit("dotfiles-vps-recovery.timer")

    with subtest("Nextcloud HTTPS and authenticated WebDAV"):
        for service in ["postgresql", "redis-nextcloud", "nginx", "phpfpm-nextcloud"]:
            machine.wait_for_unit(service + ".service")
        machine.wait_for_unit("nextcloud-cron.timer")
        cloud = "curl -sS --cacert /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt --resolve cloud.breno.science:443:127.0.0.1 https://cloud.breno.science"
        machine.wait_until_succeeds(cloud + "/status.php -f | jq -e '.installed and (.maintenance == false) and (.needsDbUpgrade == false)'")
        machine.succeed("OC_PASS=vm-only-password nextcloud-occ user:add --password-from-env --group=admin breno")
        machine.succeed("nextcloud-occ app:list --output=json | jq -e '.enabled.end_to_end_encryption'")
        capabilities = json.loads(machine.succeed(
            cloud + "/ocs/v2.php/cloud/capabilities?format=json -fu breno:vm-only-password -H 'OCS-APIRequest: true'"
        ))["ocs"]["data"]["capabilities"]["end-to-end-encryption"]
        assert capabilities["enabled"] and not capabilities["keys-exist"]
        dav = cloud + "/remote.php/dav/files/breno/"
        assert machine.succeed(dav + " -o /dev/null -w '%{http_code}' -X PROPFIND").strip() == "401"
        file_url = dav + "test.txt -fu breno:vm-only-password"
        machine.succeed(file_url + " -X PUT --data-binary nextcloud-test")
        assert machine.succeed(file_url) == "nextcloud-test"
        machine.succeed(file_url + " -X DELETE")

    # Exercise the installed plugin, exporter credentials and public Caddy routes.
    machine.succeed("systemctl start public-playback-stats.service public-playback-recent.service")
    get = "curl -fsS --cacert /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt --resolve media.breno.science:443:127.0.0.1 https://media.breno.science"
    feed = json.loads(machine.succeed(get + "/stats"))
    assert feed["schemaVersion"] == 1 and feed["music"]["plays"] == 0
    year = json.loads(machine.succeed(get + feed["years"][-1]))
    assert len(year["music"]["monthlySeconds"]) == 12
    recent = json.loads(machine.succeed(get + "/recent.json"))
    assert recent["nowPlaying"] is None and recent["lastPlayedSong"] is None
    machine.succeed("systemctl start public-playback-card.service")
    machine.succeed(get + "/profile/playback.png -o /tmp/playback-card.png")
    assert machine.succeed("od -An -N8 -tx1 /tmp/playback-card.png").split() == ["89","50","4e","47","0d","0a","1a","0a"]
    machine.succeed("test -s /var/lib/jellyfin/data/playback_reporting.db")
    machine.succeed("test -s /var/lib/jellyfin/data/public-feeds/metadata.json")

    # Exercise a real account rename twice. IDs, passwords and preferences survive.
    machine.succeed("${vps.pkgs.python3}/bin/python3 - <<'PY'\n" + """
    import importlib.util, json
    from pathlib import Path
    spec = importlib.util.spec_from_file_location('media', '${../scripts/media-stack.py}')
    media = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(media)
    cfg = json.loads(Path('/etc/media-stack.json').read_text())
    creds = json.loads(Path('/var/lib/media-stack/credentials.json').read_text())
    api = media.jellyfin(cfg, creds)
    identities = {}
    for old, new in cfg['viewerRenames'].items():
        user = next(u for u in api.call('/Users') if u['Name'] == new)
        identities[new] = user['Id']
        preferences = dict(user['Configuration'], EnableNextEpisodeAutoPlay=False)
        api.call('/Users/'+user['Id']+'/Configuration', preferences, 'POST')
        api.call('/Users/'+user['Id'], dict(user, Name=old, Configuration=preferences), 'POST')
        creds['jellyfin']['viewers'][old] = creds['jellyfin']['viewers'].pop(new)
    media.write_json(Path(cfg['stateDir'])/'credentials.json', creds)
    media.prepare(cfg)
    creds = json.loads(Path('/var/lib/media-stack/credentials.json').read_text())
    for attempt in range(2):
        media.rename_viewers(api, cfg, creds)
        users = api.call('/Users')
        assert {user["Name"] for user in users} == {cfg["jellyfinAdmin"], *cfg["viewers"]}
        for name, identity in identities.items():
            user = next(u for u in users if u['Name'] == name)
            assert user['Id'] == identity
            assert not user['Configuration']['EnableNextEpisodeAutoPlay']
            login = media.API(cfg['ports']['jellyfin'], headers={'Authorization': 'MediaBrowser Client="VM", Device="VM", DeviceId="vm-'+name+'", Version="1"'})
            result = login.call('/Users/AuthenticateByName', {'Username': name, 'Pw': creds['jellyfin']['viewers'][name]})
            assert result['User']['Id'] == identity
        assert not set(cfg['viewerRenames']) & set(creds['jellyfin']['viewers'])
    """ + "\nPY")

    machine.succeed("PATH=${vps.pkgs.jellyfin-ffmpeg}/bin:$PATH ${vps.pkgs.python3}/bin/python3 ${./album_share_fixture.py}", timeout=240)
    broker_dir = machine.succeed("dirname $(systemctl show -p ExecStart --value media-releases | grep -o '/nix/store/[^ ]*/media-releases.py' | head -1)").strip()
    machine.succeed("PATH=${vps.pkgs.jellyfin-ffmpeg}/bin:$PATH PYTHONPATH="+shlex.quote(broker_dir)+
                    " ${vps.pkgs.python3}/bin/python3 ${./early_playback_fixture.py} "+shlex.quote(broker_dir), timeout=400)

    def control(action, payload):
        command = "printf %s " + shlex.quote(json.dumps(payload)) + " | dotfiles-vps-control " + action
        return json.loads(machine.succeed(command))

    current = machine.succeed("readlink -f /run/current-system").strip()
    bootstrap_key = "restrict " + ${builtins.toJSON (vps.pkgs.lib.trim (builtins.readFile ../config/vps-deploy-key.pub))}
    machine.succeed("mkdir -p /root/.ssh; printf %s " + shlex.quote("# unrelated key entry\n" + bootstrap_key + "\n") + " > /root/.ssh/authorized_keys")
    machine.succeed("nix-env --profile /nix/var/nix/profiles/system --set " + shlex.quote(current))
    transaction = control("stage", {"path": current, "sha": "d" * 40})
    token = transaction["token"]
    backup = control("backup", {"token": token})
    assert backup["sha256"] == machine.succeed("sha256sum " + shlex.quote(backup["path"])).split()[0]
    assert machine.succeed("stat -c %a " + shlex.quote(backup["path"])).strip() == "600"
    machine.wait_for_unit("caddy.service")
    control("ack", {"token": token, "sha256": backup["sha256"]})
    control("begin", {"token": token, "choice": "switch"})
    machine.wait_until_succeeds("dotfiles-vps-control status | jq -e '.phase == \"awaiting_confirmation\"'")
    assert machine.succeed("cat /root/.ssh/authorized_keys").strip() == "# unrelated key entry"
    # Simulate a disconnected client: expire its lease and invoke the real watchdog.
    machine.succeed("${vps.pkgs.python3}/bin/python3 -c " + shlex.quote(
        "import json; from pathlib import Path; p=Path('/var/lib/dotfiles-vps/state.json'); s=json.loads(p.read_text()); s['deadline']=0; p.write_text(json.dumps(s))"))
    machine.succeed("systemctl start dotfiles-vps-recovery.service")
    machine.wait_until_succeeds("dotfiles-vps-control status | jq -e '.phase == \"rolled_back\"'")
    machine.succeed("test -f " + shlex.quote(backup["path"]))

    # Schedule the same test generation for boot, then exercise cold backup
    # and explicit confirmation after an actual VM reboot.
    transaction = control("stage", {"path": current, "sha": "e" * 40})
    token = transaction["token"]
    before_boot = control("backup", {"token": token})
    control("ack", {"token": token, "sha256": before_boot["sha256"]})
    control("begin", {"token": token, "choice": "boot"})
    machine.wait_until_succeeds("dotfiles-vps-control status | jq -e '.phase == \"boot_pending\"'")
    machine.shutdown()
    machine.start()
    machine.wait_for_unit("media-stack-setup.service")
    machine.wait_for_unit("caddy.service")
    status = json.loads(machine.succeed("dotfiles-vps-control status"))
    assert status["phase"] == "awaiting_confirmation"
    assert status["backup_ack"] is False
    assert status["backup"]["path"] != before_boot["path"]
    control("ack", {"token": token, "sha256": status["backup"]["sha256"]})
    control("confirm", {"token": token})
    machine.succeed("dotfiles-vps-control status | jq -e '.phase == \"confirmed\"'")
  '';
}
