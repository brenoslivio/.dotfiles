{ config, lib, pkgs, ... }:
let
  cfg = config.services.media-stack;
  py = "${pkgs.python3}/bin/python3";
  public = "/var/lib/jellyfin-public";
  private = "/var/lib/jellyfin/data/public-feeds";
  owner = "breno";
  bundle = pkgs.fetchurl {
    url = "https://repo.jellyfin.org/files/plugin/playback-reporting/playback-reporting_19.0.0.0.zip";
    hash = "sha256-ZZn22EQG4XChdtUXfd6gSvaC3bLzT+lCQ5LyqBpREYA=";
  };
  files = pkgs.runCommand "public-playback-exporter" {} ''
    mkdir -p "$out"
    cp ${../../scripts/public_playback.py} "$out/public_playback.py"
    cp ${../../scripts/media-stack.py} "$out/media_stack.py"
  '';
  plugin = pkgs.runCommand "jellyfin-playback-reporting-19" { nativeBuildInputs = [ pkgs.unzip ]; } ''
    mkdir -p "$out"
    unzip -q ${bundle} -d "$out"
  '';
  exporter = mode: {
    description = "Export public Jellyfin ${mode} for ${owner}";
    requires = [ "public-playback-login.service" ];
    after = [ "public-playback-login.service" "media-stack-setup.service" ];
    environment.PUBLIC_MEDIA_ORIGIN = "https://${cfg.jellyfinDomain}";
    environment.PYTHONTZPATH = "${pkgs.tzdata}/share/zoneinfo";
    serviceConfig = {
      Type = "oneshot";
      User = "jellyfin";
      ExecStart = "${py} ${files}/public_playback.py ${mode} ${owner} ${toString cfg.ports.jellyfin}";
      LoadCredential = [ "login:/run/public-playback-auth/login" ];
      UMask = "0077";
      ProtectSystem = "strict";
      ReadWritePaths = [ private public ];
      ProtectHome = true;
      NoNewPrivileges = true;
      PrivateTmp = true;
    };
  };
  timer = interval: {
    wantedBy = [ "timers.target" ];
    timerConfig = { OnBootSec = "30s"; OnUnitInactiveSec = interval; AccuracySec = "2s"; };
  };
in {
  systemd.tmpfiles.rules = [
    "d ${public} 0755 jellyfin jellyfin -"
  ];
  systemd.services.jellyfin.preStart = lib.mkAfter ''
    dir="/var/lib/jellyfin/plugins/Playback Reporting_19.0.0.0"
    mkdir -p "$dir"
    install -d -m700 ${private}
    install -m644 ${plugin}/*.dll "$dir/"
    if ! test -f "$dir/meta.json"; then install -m644 ${plugin}/meta.json "$dir/meta.json"; fi
    ${py} - <<'PY'
    import os
    from pathlib import Path
    from xml.etree import ElementTree as ET
    path = Path('/var/lib/jellyfin/config/playback_reporting.xml')
    root = ET.parse(path).getroot() if path.exists() else ET.Element('ReportPlaybackOptions')
    age = root.find('MaxDataAge')
    if age is None:
        age = ET.SubElement(root, 'MaxDataAge')
    if age.text != '-1':
        age.text = '-1'
        temp = path.with_suffix('.xml.new')
        ET.ElementTree(root).write(temp, encoding='utf-8', xml_declaration=True)
        os.replace(temp, path)
    PY
    if ! test -s ${private}/tracking-since; then date -u +%FT%TZ > ${private}/tracking-since; fi
  '';
  systemd.services.public-playback-login = {
    requires = [ "media-stack-prepare.service" ];
    after = [ "media-stack-prepare.service" ];
    partOf = [ "media-stack-prepare.service" ];
    serviceConfig = {
      Type = "oneshot"; RemainAfterExit = true;
      RuntimeDirectory = "public-playback-auth"; RuntimeDirectoryMode = "0700"; UMask = "0077";
      ProtectSystem = "strict"; ProtectHome = true; NoNewPrivileges = true;
    };
    script = ''
      ${py} - <<'PY'
      import json, os
      from pathlib import Path
      credentials = json.loads(Path('/var/lib/media-stack/credentials.json').read_text())['jellyfin']
      if credentials['username'] != '${owner}':
          raise RuntimeError('Public playback account mismatch')
      path = Path('/run/public-playback-auth/login')
      temp = path.with_suffix('.new')
      temp.write_text(json.dumps({'Username': credentials['username'], 'Pw': credentials['password']}))
      os.replace(temp, path)
      PY
    '';
  };
  systemd.services.public-playback-recent = exporter "recent";
  systemd.services.public-playback-stats = exporter "stats";
  systemd.services.public-playback-card = {
    description = "Render the public playback card for GitHub";
    after = [ "public-playback-recent.service" "public-playback-stats.service" ];
    unitConfig.ConditionPathExists = "${public}/recent.json";
    environment.PUBLIC_MEDIA_ORIGIN = "https://${cfg.jellyfinDomain}";
    environment.PYTHONTZPATH = "${pkgs.tzdata}/share/zoneinfo";
    serviceConfig = {
      Type = "oneshot";
      User = "jellyfin";
      ExecStart = "${pkgs.python3.withPackages (ps: [ ps.pillow ])}/bin/python3 ${../../scripts/playback_card.py} ${public} ${pkgs.inter}/share/fonts/truetype/InterVariable.ttf";
      StateDirectory = "jellyfin-public/profile";
      StateDirectoryMode = "0755";
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateNetwork = true;
      PrivateTmp = true;
      NoNewPrivileges = true;
    };
  };
  systemd.timers.public-playback-card = timer "30s";
  systemd.timers.public-playback-recent = timer "30s";
  systemd.timers.public-playback-stats = timer "15min";

  services.caddy.virtualHosts.${cfg.jellyfinDomain}.extraConfig = lib.mkBefore ''
    handle /profile/playback.png {
      root * ${public}
      header Content-Type image/png
      header Cache-Control "no-cache"
      file_server
    }
    @playbackArt path_regexp playbackArt ^/art/[0-9a-f]{64}[.]jpg$
    handle @playbackArt {
      root * ${public}
      header Content-Type image/jpeg
      header Cache-Control "public, max-age=86400"
      header Access-Control-Allow-Origin "https://breno.science"
      file_server
    }
    @playback path /stats /recent.json
    @playbackYear path_regexp playbackYear ^/stats/([0-9]{4})[.]json$
    handle @playback {
      root * ${public}
      header Content-Type application/json
      header Cache-Control "public, max-age=15"
      header Access-Control-Allow-Origin "https://breno.science"
      rewrite /stats /reports/index.json
      file_server
    }
    handle @playbackYear {
      root * ${public}
      header Content-Type application/json
      header Cache-Control "public, max-age=300"
      header Access-Control-Allow-Origin "https://breno.science"
      rewrite * /reports/{re.playbackYear.1}.json
      file_server
    }
  '';
}
