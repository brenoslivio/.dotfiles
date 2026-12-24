{ config, pkgs, ... }:
let
  client = config.services.nextcloud-client.package;
  # The client copies its defaults on first use, then reads the editable user list.
  exclusions = pkgs.writers.writePython3 "nextcloud-exclusions" {} ''
    import os
    from pathlib import Path
    from tempfile import NamedTemporaryFile

    directory = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config")
    directory = directory / "Nextcloud"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "sync-exclude.lst"
    if not target.exists() and (directory / "exclude.lst").exists():
        target = directory / "exclude.lst"
    if target.is_symlink():
        raise SystemExit(f"Refusing to replace symlink {target}")

    defaults = Path("${client}/etc/Nextcloud/sync-exclude.lst")  # noqa: E501
    original = (target if target.exists() else defaults).read_text()
    rules = [".git/", ".venv/", "venv/", "node_modules/", "__pycache__/",
             ".pytest_cache/", ".mypy_cache/", ".direnv/", "result"]
    # A leading ] allows deletion. Never grant it for these exclusions.
    lines = [line for line in original.splitlines()
             if line.removeprefix("]") not in rules]
    updated = "\n".join(lines + rules) + "\n"
    if updated != original or not target.exists():
        with NamedTemporaryFile(mode="w", dir=directory, delete=False) as tmp:
            tmp.write(updated)
        os.replace(tmp.name, target)
  '';
in {
  services.nextcloud-client = {
    enable = true;
    startInBackground = true;
  };
  home.packages = [ client ];
  systemd.user.services.nextcloud-client.Service.ExecStartPre = toString exclusions;
}
