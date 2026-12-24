{ pkgs, ... }:
let
  domain = "cloud.breno.science";
  port = 8081;
in {
  services.nextcloud = {
    enable = true;
    package = pkgs.nextcloud35;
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
