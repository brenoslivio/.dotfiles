{ runCommand, python3, papirus-icon-theme }:
# Only override places. Keep the upstream package substitutable for GTK and Qt.
runCommand "papirus-dark-magenta" { } ''
  ${python3}/bin/python - "${papirus-icon-theme}/share/icons/Papirus-Dark" "$out" <<'PY'
  import configparser, sys
  from pathlib import Path

  base = Path(sys.argv[1])
  theme = Path(sys.argv[2]) / 'share/icons/Papirus-Dark-Magenta'
  index = configparser.ConfigParser(interpolation=None)
  index.optionxform = str
  index.read(base / 'index.theme')
  meta = index['Icon Theme']
  meta.update(Name=theme.name, Inherits=base.name)
  for key in ('Directories', 'ScaledDirectories'):
      meta[key] = ','.join(d for d in meta[key].split(',') if d.endswith('/places'))
  for section in list(index.sections()):
      if section == 'Icon Theme':
          continue
      if not section.endswith('/places'):
          del index[section]
          continue
      places = base / section
      target = theme / section
      target.mkdir(parents=True)
      # Follow the aliases (e.g. inode-directory -> folder) up to the
      # generic icon. Explicitly named colour variants keep their own colour.
      variants = {p.name.replace('-magenta', "", 1): p for p in places.glob('*-magenta*.svg')
                  if p.name.startswith(('folder-', 'user-')) and not p.is_symlink()}
      if places.resolve().parent.name == "16x16":
          variants.clear()
      for icon in places.glob('*.svg'):
          src = icon
          while src.name not in variants and src.is_symlink():
              src = src.parent / src.readlink()
          if src.name in variants:
              (target / icon.name).symlink_to(variants[src.name])
          elif not variants:
              (target / icon.name).symlink_to(icon)
  with (theme / 'index.theme').open('w') as f:
      index.write(f, space_around_delimiters=False)
  PY
  test -s "$out/share/icons/Papirus-Dark-Magenta/48x48/places/folder.svg"
''
