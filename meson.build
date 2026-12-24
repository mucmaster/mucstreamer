# MUCstreamer: Python services, commands, web page and units for the Raspberry Pi.
# Built into a Debian package by debian/rules through debhelper (see BUILDING.md).
# The version comes from the release tag, never a file in the repository:
# BUILD-INFO's "version" in a package build, else git describe, else 0+unknown (scripts/version.py).
project('mucstreamer',
  version : run_command('python3', meson.current_source_dir() / 'scripts/version.py', check : true).stdout().strip(),
  license : 'MIT',
  meson_version : '>= 0.61',
  default_options : ['prefix=/usr', 'sysconfdir=/etc'])

python3 = find_program('python3')
libdir = get_option('prefix') / 'lib/mucstream'
unitdir = get_option('prefix') / 'lib/systemd/system'

modules = files(
  'src/mucstream/mucstream_admin.py', 'src/mucstream/mucstream_art.py', 'src/mucstream/mucstream_browsers.py', 'src/mucstream/mucstream_buildinfo.py',
  'src/mucstream/mucstream_ca.py',
  'src/mucstream/mucstream_control.py', 'src/mucstream/mucstream_display.py', 'src/mucstream/mucstream_favorites.py',
  'src/mucstream/mucstream_identify.py',
  'src/mucstream/mucstream_music.py',
  'src/mucstream/mucstream_mdnsname.py', 'src/mucstream/mucstream_netmon.py', 'src/mucstream/mucstream_played.py',
  'src/mucstream/mucstream_player.py',
  'src/mucstream/mucstream_reset.py',
  'src/mucstream/mucstream_settings.py', 'src/mucstream/mucstream_sshkeys.py', 'src/mucstream/mucstream_svcconf.py',
  'src/mucstream/mucstream_update.py', 'src/mucstream/mucstream_volume.py',
  'src/mucstream/mucstream_web.py', 'src/mucstream/mucstream_webca.py',
  'src/mucstream/mucstream_wifiwatch.py')
install_data(modules, install_dir : libdir)
# Not installed here: src/mucstream/mucstream_qobuz.py, bin/mucstream-qobuz and www-qobuz/. They are the
# mucstreamer-qobuz package (debian/mucstreamer-qobuz.install), which only MUCSTREAMER_QOBUZ=1 builds.
# BUILD-INFO (JSON, written by a release build; absent in a developer's build): the version and the commit the
# package was built from. mucstream_control.bundle_version() reads it.
fs = import('fs')
if fs.exists('BUILD-INFO')
  install_data('BUILD-INFO', install_dir : libdir)
endif
install_data('src/mucstream/mucstream_provision.py',
  install_dir : libdir, install_mode : 'rwxr-xr-x')
install_data('bin/mucstream-pair', 'bin/mucstream-reset', 'bin/mucstream-library',
  install_dir : get_option('bindir'), install_mode : 'rwxr-xr-x')
install_subdir('www', install_dir : get_option('datadir') / 'mucstream')
# The phrases the HDMI screen's progress line spells (/etc/mucstream/phrases overrides it).
install_data('data/phrases', install_dir : get_option('datadir') / 'mucstream')

install_data(
  ['systemd/mucstream-provision.service', 'systemd/mucstream-control.service',
   'systemd/mucstream-wifiwatch.service', 'systemd/mucstream-web.service',
   'systemd/mucstream-display.service', 'systemd/mucstream-update.service',
   'systemd/mucstream-update.timer'],
  install_dir : unitdir)
install_data('systemd/mpd.service.d/mucstream.conf', install_dir : unitdir / 'mpd.service.d')
# upmpdcli reads MUCstreamer's own file in /etc/mucstream (mucstream_svcconf.py).
install_data('systemd/upmpdcli.service.d/mucstream.conf', install_dir : unitdir / 'upmpdcli.service.d')
install_data('systemd/mucstream.sysusers', rename : 'mucstream.conf',
  install_dir : get_option('prefix') / 'lib/sysusers.d')
install_data('systemd/mucstream.tmpfiles', rename : 'mucstream.conf',
  install_dir : get_option('prefix') / 'lib/tmpfiles.d')
# For a deploy tool: what an install may change (back it up first), and a read-only health check.
install_data('deploy/muc-state', install_dir : get_option('datadir') / 'mucstreamer')
install_data('deploy/muc-check', install_dir : get_option('prefix') / 'lib/mucstreamer',
  install_mode : 'rwxr-xr-x')
# Files for other programs: avahi only reads /etc; NetworkManager also reads /usr/lib.
install_data('conf/avahi/mucstream.service', install_dir : get_option('sysconfdir') / 'avahi/services')
install_data('conf/NetworkManager/mucstream-wifi-powersave.conf',
  install_dir : get_option('prefix') / 'lib/NetworkManager/conf.d')

test('python', python3, args : ['-m', 'unittest', 'discover', '-s', meson.project_source_root() / 'tests'],
  env : ['PYTHONDONTWRITEBYTECODE=1', 'MUCSTREAM_SRC=' + meson.project_source_root(),
         'MUCSTREAM_VERSION=' + meson.project_version()])
