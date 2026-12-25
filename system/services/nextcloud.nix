{ pkgs, ... }:
let
  domain = "cloud.breno.science";
  port = 8081;
in {
  services.nextcloud = {
    enable = true;
    package = pkgs.nextcloud35;
    # Keep the app store available for other apps when adding a Nix-managed app.
    appstoreEnable = true;
    # 2.7 fixes renames inside encrypted folders. Use the packaged app once it catches up.
    extraApps.end_to_end_encryption = pkgs.fetchNextcloudApp {
      appName = "end_to_end_encryption";
      appVersion = "2.7.0";
      url = "https://github.com/nextcloud-releases/end_to_end_encryption/releases/download/v2.7.0/end_to_end_encryption-v2.7.0.tar.gz";
      hash = "sha256-F+CkMraMh1mIZF4lyhArVsZbm1A30VuRFVFLoXWilpU=";
      license = "agpl3Plus";
    };
    hostName = domain;
    https = true;
    maxUploadSize = "512M";
    database.createLocally = true;
    config.dbtype = "pgsql";
    configureRedis = true;
    settings = {
      trusted_proxies = [ "127.0.0.1" ];
      overwriteprotocol = "https";
      "overwrite.cli.url" = "https://${domain}";
      default_phone_region = "BR";
    };
  };

  # Caddy terminates TLS. Keep the Nextcloud module's nginx and FastCGI rules.
  services.nginx.virtualHosts.${domain}.listen = [
    { addr = "127.0.0.1"; inherit port; }
  ];
  services.caddy.virtualHosts.${domain}.extraConfig = ''
    reverse_proxy 127.0.0.1:${toString port}
  '';
}
