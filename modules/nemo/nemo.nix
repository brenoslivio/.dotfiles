{ lib, pkgs, ... }:

{
  home.file = {
    ".local/share/nemo/actions/compress.nemo_action".source = ./compress.nemo_action;
    ".local/share/nemo/actions/extracthere.nemo_action".source = ./extracthere.nemo_action;
  };

  # GVfs metadata needs the user's session bus, unavailable during boot activation.
  systemd.user.services.nemo-folder-icons = {
    Unit = {
      Description = "Set Nemo folder icons";
      After = [ "graphical-session.target" ];
      PartOf = [ "graphical-session.target" ];
    };
    Service = {
      Type = "oneshot";
      ExecStart = toString (pkgs.writeShellScript "nemo-folder-icons" ''
        set_folder_icon() {
          if [[ -d "$HOME/$1" ]]; then
            ${lib.getExe' pkgs.glib "gio"} set "$HOME/$1" metadata::custom-icon-name "$2" ||
              echo "Could not set the icon for $1" >&2
          fi
        }
        set_folder_icon Documents folder-documents
        set_folder_icon Downloads folder-download
        set_folder_icon Pictures folder-pictures
      '');
    };
    Install.WantedBy = [ "graphical-session.target" ];
  };
}
