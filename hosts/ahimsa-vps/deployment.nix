{ lib, pkgs, ... }:
let
  deploymentKey = "restrict ${lib.trim (builtins.readFile ../../config/vps-deploy-key.pub)}";
in {
  imports = [ ../../system/services/vps-updates.nix ];

  users.users.root.openssh.authorizedKeys.keys = lib.mkAfter [ deploymentKey ];
  # The first deployment uses a temporary copy in root's personal key file.
  # Remove it only once both generations have the key, so first-deploy rollback
  # retains GitHub's SSH access too.
  system.activationScripts.vps-deployment-key = {
    deps = [ "etc" ];
    text = ''
      ${pkgs.python3}/bin/python3 - <<'PY'
      import os, tempfile
      from pathlib import Path
      key = ${builtins.toJSON deploymentKey}
      managed = Path('/etc/ssh/authorized_keys.d/root')
      previous = Path('/run/current-system/etc/ssh/authorized_keys.d/root')
      bootstrap = Path('/root/.ssh/authorized_keys')
      if all(p.exists() and key in p.read_text().splitlines() for p in (managed, previous)) and bootstrap.is_file() and not bootstrap.is_symlink():
          lines = bootstrap.read_text().splitlines()
          if key in lines:
              with tempfile.NamedTemporaryFile('w', dir=bootstrap.parent, delete=False) as stream:
                  stream.write("".join(line+'\n' for line in lines if line != key))
                  temporary = stream.name
              os.replace(temporary, bootstrap)
      PY
    '';
  };
}
