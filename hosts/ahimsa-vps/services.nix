{ primaryUserEmail, ... }:
{
  imports = [
    ./deployment.nix
    ../../system/services/nix-cache.nix
    ../../system/services/nextcloud.nix
    ../../system/services/ayakaleaf.nix
    ../../system/services/media-stack.nix
    ../../system/services/public-playback.nix
  ];

  services.journald.settings.Journal.SystemMaxUse = "200M";
  services.caddy.email = primaryUserEmail;
  services.ayakaleaf.enable = true;

  virtualisation.oci-containers.backend = "docker";

  services.media-stack = {
    enable = true;
    components.lidarr = true;
    # Install the private Finland P2P WireGuard profile before deployment.
    vpn = {
      enable = true;
      configFile = "/var/lib/private/proton-vpn/finland.conf";
      portForwarding = true;
    };
    root = "/srv/media-test";
    budgetGiB = null;
    minFreeGiB = 0;
    memoryHigh = "2500M";
    memoryMax = "3G";
    cpuQuota = "180%";
    maxSizeMBPerMinute = null;
    allowAllQualities = true;
    jellyfinAdmin = "breno";
    viewers = [ "bianca" ];
    autoApproveViewers = [];
    viewerRenames = { partner = "bianca"; };
    indexers = [ "yts" "knaben" "torrentdownload" ];
    flaresolverr.enable = true;
    comet.enable = true;
    earlyPlaybackPilot = true;
    automaticSearch = false;
    manualReleaseSelection = true;
    jellyfinEnhanced = true;
    personalHome = true;
    playbackPolish = true;
    jellyfinDomain = "media.breno.science";
    # Caddy reaches Jellyfin on loopback; keep the application port private.
    jellyfinLanInterfaces = [];
    subtitleLanguages = [ "pb" "en" ];
  };
}
