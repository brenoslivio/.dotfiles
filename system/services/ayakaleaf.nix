{ config, lib, pkgs, primaryUserEmail, ... }:

let
  domain = "latex.breno.science";
  state = "/var/lib/ayakaleaf";
  version = "6.3.4";
  src = pkgs.fetchFromGitHub {
    owner = "ayaka-notes";
    repo = "toolkit";
    rev = "c0afa1fae3de1a65dea2da5eca026c28f87786e5";
    hash = "sha256-/HzyJVEEd9D5EbEvE/A5Kqoa05ANGQr5kt4Nsic//Zk=";
  };
  toolkit = pkgs.runCommand "ayakaleaf-toolkit-${version}" {} ''
    mkdir -p "$out/config"
    cp -R ${src}/{bin,lib} "$out/"
    patchShebangs "$out/bin"
    ln -s ${state}/data "$out/data"
    echo ${version} > "$out/config/version"
    cat > "$out/config/overleaf.rc" <<'RC'
    PROJECT_NAME=ayakaleaf
    SERVER_PRO=true
    OVERLEAF_IMAGE_NAME=ghcr.io/ayaka-notes/overleaf-pro
    OVERLEAF_LISTEN_IP=127.0.0.1
    OVERLEAF_PORT=8099
    OVERLEAF_DATA_PATH=data/overleaf
    MONGO_IMAGE=mongo
    MONGO_VERSION=8.0
    MONGO_DATA_PATH=data/mongo
    REDIS_IMAGE=redis:7.4
    REDIS_AOF_PERSISTENCE=true
    SIBLING_CONTAINERS_ENABLED=false
    RC
    cat > "$out/config/variables.env" <<'ENV'
    OVERLEAF_APP_NAME=AyakaLeaf Pro
    OVERLEAF_ADMIN_EMAIL=${primaryUserEmail}
    OVERLEAF_SITE_URL=https://${domain}
    OVERLEAF_BEHIND_PROXY=true
    OVERLEAF_SECURE_COOKIE=true
    OVERLEAF_ALLOW_PUBLIC_REGISTRATION=false
    OVERLEAF_ALLOW_PUBLIC_ACCESS=false
    OVERLEAF_DISABLE_LINK_SHARING=true
    OVERLEAF_ALLOW_ANONYMOUS_READ_AND_WRITE_SHARING=false
    EXTERNAL_AUTH=none
    ENABLED_LINKED_FILE_TYPES=project_file,project_output_file
    ENV
    cat > "$out/config/docker-compose.override.yml" <<'YAML'
    services:
      sharelatex:
        cgroup_parent: ayakaleaf.slice
        container_name: ayakaleaf-editor
        image: ghcr.io/ayaka-notes/overleaf-pro:${version}@sha256:0063f0fdcdb38b92e15941c234c48d84a61f54bf6f37badf1dec8bce68af63db
        env_file:
          - ${state}/secrets.env
      mongo:
        cgroup_parent: ayakaleaf.slice
        container_name: ayakaleaf-mongo
        image: docker.io/library/mongo:8.0@sha256:872223afd9b2ea8688ed47dad8abbc1eef89d8f2ef4c4a1bebfb448f09420ae2
        command: ["mongod", "--replSet", "overleaf", "--wiredTigerCacheSizeGB", "0.25"]
      redis:
        cgroup_parent: ayakaleaf.slice
        container_name: ayakaleaf-redis
        image: docker.io/library/redis:7.4@sha256:db5f4f7bb77caf012de2902f3b4667ff020a9e6b67e4216a027b58f72ba90eb4
    YAML
  '';
  compose = "${toolkit}/bin/docker-compose";
in {
  options.services.ayakaleaf.enable = lib.mkEnableOption "private AyakaLeaf Pro editor";
  config = lib.mkIf config.services.ayakaleaf.enable {
    virtualisation.docker.enable = true;
    # Store unpacked layers once on the shared VPS filesystem.
    virtualisation.docker.daemon.settings.features.containerd-snapshotter = false;
    # Reserve headroom for Jellyfin on the shared two-core VPS.
    systemd.slices.ayakaleaf.sliceConfig = {
      CPUWeight = 40;
      MemoryHigh = "2G";
      MemoryMax = "2304M";
      MemorySwapMax = "512M";
    };
    systemd.services.ayakaleaf = {
      description = "Private AyakaLeaf Pro editor";
      requires = [ "docker.service" ];
      after = [ "docker.service" "network-online.target" ];
      wants = [ "network-online.target" ];
      wantedBy = [ "multi-user.target" ];
      path = with pkgs; [ docker docker-compose bash coreutils gnugrep gnused openssl curl ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        StateDirectory = "ayakaleaf";
        StateDirectoryMode = "0700";
        TimeoutStartSec = "20min";
        TimeoutStopSec = "3min";
        ExecStopPost = "${compose} down --timeout 60";
      };
      preStart = ''
        umask 077
        mkdir -p ${state}/data/{overleaf,mongo,redis,git-bridge}
        if [[ ! -s ${state}/secrets.env ]]; then
          secret=$(openssl rand -base64 32)
          printf 'OVERLEAF_INVITE_TOKEN_SECRET=%s\n' "$secret" > ${state}/secrets.env.tmp
          mv ${state}/secrets.env{.tmp,}
        fi
      '';
      script = ''
        ${compose} up -d --wait mongo
        ${compose} exec -T mongo mongosh --quiet --eval '
          try { rs.status() }
          catch (err) {
            if (err.codeName !== "NotYetInitialized") throw err;
            const result = rs.initiate({_id: "overleaf", members: [{_id: 0, host: "mongo:27017"}]});
            if (!result.ok) throw new Error(JSON.stringify(result));
          }
        '
        for attempt in {1..60}; do
          if ${compose} exec -T mongo mongosh --quiet --eval 'quit(db.hello().isWritablePrimary ? 0 : 1)'; then break; fi
          if [[ $attempt == 60 ]]; then exit 1; fi
          sleep 1
        done
        ${compose} up -d
        curl --fail --silent --show-error --retry-all-errors --retry 90 --retry-delay 2 \
          --max-time 5 http://127.0.0.1:8099/status >/dev/null
      '';
    };
    services.caddy.virtualHosts.${domain}.extraConfig = ''
      @bootstrap path /launchpad /launchpad/* /register /register/*
      respond @bootstrap 404
      reverse_proxy 127.0.0.1:8099
    '';
  };
}
