{ lib, pkgs, ... }:
let
  receive = pkgs.writeShellScript "nix-cache-receive" ''
    exec ${pkgs.coreutils}/bin/timeout 20m ${pkgs.python3}/bin/python3 ${../../scripts/cache_receive.py}
  '';
in {
  users.groups.cache-upload = {};
  users.users.cache-upload = {
    isSystemUser = true;
    group = "cache-upload";
    home = "/var/lib/nix-cache";
    shell = pkgs.bashInteractive;
    openssh.authorizedKeys.keys = [
      ''restrict,command="${receive}" ${lib.trim (builtins.readFile ../../config/nix-cache-upload.pub)}''
    ];
  };
  users.users.caddy.extraGroups = [ "cache-upload" ];
  systemd.tmpfiles.rules = [
    "d /var/lib/nix-cache 0750 cache-upload cache-upload -"
    "d /var/lib/nix-cache/public 0750 cache-upload cache-upload -"
    "d /var/lib/nix-cache/public/nar 0750 cache-upload cache-upload -"
    "d /var/lib/nix-cache-auth 0750 root caddy -"
  ];
  services.caddy.virtualHosts."cache.breno.science" = {
    logFormat = null;
    extraConfig = ''
      basic_auth {
        import /var/lib/nix-cache-auth/users*
      }
      @info path /nix-cache-info
      respond @info "StoreDir: /nix/store
      WantMassQuery: 1
      Priority: 50" 200
      root * /var/lib/nix-cache/public
      file_server
    '';
  };
}
