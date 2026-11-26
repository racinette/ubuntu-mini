#!/usr/bin/env python3
"""Install common desktop configuration. Run as root in the target Ubuntu system."""
import os
import argparse
import configparser
from pathlib import Path
import pwd
import shutil
import subprocess
import xml.etree.ElementTree as ET

from audio import seed_microphone_level
from comfort import install as install_comfort
from firmware import install as install_sensor_firmware
from voice import install as install_voice
from notifications import install as install_notifications
from battery import install as install_battery

HERE = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--user', help='Existing desktop account; defaults to the account invoking sudo')
parser.add_argument('--defer-activation', action='store_true',
                    help='Prepare networking and login for reboot; keep the current session running')
args = parser.parse_args()

def write(path, text, mode=0o644):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + '.minion.tmp')
    temporary.write_text(text)
    temporary.chmod(mode)
    temporary.replace(target)

def run(*args):
    subprocess.run(args, check=True)

if os.geteuid() != 0:
    raise SystemExit('Run this script as root in the installed target')
if 'ID=ubuntu' not in Path('/etc/os-release').read_text():
    raise SystemExit('This provisioning targets Ubuntu')
username = args.user or os.environ.get('SUDO_USER')
if not username or username == 'root':
    raise SystemExit('Use sudo from your desktop account, or pass --user USERNAME')
user = pwd.getpwnam(username)
if user.pw_uid < 1000:
    raise SystemExit('Select an existing regular desktop account')
os.environ['DEBIAN_FRONTEND'] = 'noninteractive'
os.environ['LC_ALL'] = 'C'
# Prevent the newly installed greeter from taking over the setup console.
mask = Path('/run/systemd/system/greetd.service')
created_mask = args.defer_activation and not (mask.exists() or mask.is_symlink())
if created_mask:
    run('systemctl', 'mask', '--runtime', 'greetd.service')
try:
    run('apt-get', 'install', '-y', '--no-install-recommends', *HERE.joinpath('packages.txt').read_text().split())
finally:
    if created_mask:
        run('systemctl', 'unmask', '--runtime', 'greetd.service')
battery_changed = install_battery()
if install_sensor_firmware():
    print('Installed verified WIN Mini BMI260 motion-sensor firmware.')
# Ubuntu splits these rules out of brightnessctl as a recommended package.
# Our no-recommends install includes them explicitly; they grant video-group
# writes to screen backlights. New group membership takes effect next login.
run('usermod', '-a', '-G', 'video', user.pw_name)
for name in ('minion-session', 'minion-session-ready', 'minion-lock', 'minion-idle', 'minion-idle-controls', 'minion-rear-buttons', 'minion-status', 'minion-gamepad', 'minion-workspaces', 'minion-window-picker', 'minion-proxy-ui', 'minion-night-light', 'minion-terminal', 'minion-screenshot', 'minion-voice', 'minion-layout-popup', 'minion-battery-warnings', 'minion-thermal-log', 'minion-wifi'):
    write('/usr/local/bin/' + name, HERE.joinpath(name).read_text(), 0o755)
write('/etc/minion/sway.conf', HERE.joinpath('sway.conf').read_text())
write('/etc/minion/gamepad.json', HERE.joinpath('gamepad.json').read_text())
# Sway 1.9's bar shows nm-applet's icon but cannot draw its indicator menu, so
# minion-wifi supplies the pick-and-connect flow; the GTK chooser it replaced
# is removed on upgrade and the connection editor remains for the rest.
for obsolete in ('/usr/local/bin/minion-network', '/usr/local/share/applications/minion-network.desktop'):
    Path(obsolete).unlink(missing_ok=True)
write('/usr/local/share/applications/minion-wifi.desktop', HERE.joinpath('minion-wifi.desktop').read_text())
write('/usr/local/share/applications/minion-proxy-ui.desktop', HERE.joinpath('minion-proxy-ui.desktop').read_text())
write('/usr/local/share/applications/minion-night-light.desktop', HERE.joinpath('minion-night-light.desktop').read_text())
install_comfort(user)
install_voice(user)
chromium_init = Path(user.pw_dir) / '.chromium-browser.init'
if not chromium_init.exists():
    write(chromium_init, HERE.joinpath('chromium.init').read_text(), 0o600)
    os.chown(chromium_init, user.pw_uid, user.pw_gid)
# Seed browser and media handlers; retain explicit personal choices on reruns.
mimeapps = Path(user.pw_dir) / '.config/mimeapps.list'
desktop_defaults = configparser.ConfigParser(interpolation=None)
desktop_defaults.optionxform = str
desktop_defaults.read(HERE / 'mimeapps.list')
associations = configparser.ConfigParser(interpolation=None)
associations.optionxform = str
associations.read(mimeapps)
if not associations.has_section('Default Applications'):
    associations.add_section('Default Applications')
changed = False
for kind, applications in desktop_defaults['Default Applications'].items():
    if kind not in associations['Default Applications']:
        associations['Default Applications'][kind] = applications
        changed = True
if changed:
    created_parent = not mimeapps.parent.exists()
    mimeapps.parent.mkdir(parents=True, exist_ok=True)
    if created_parent:
        os.chown(mimeapps.parent, user.pw_uid, user.pw_gid)
    with mimeapps.open('w') as stream:
        associations.write(stream, space_around_delimiters=False)
    mimeapps.chmod(0o600)
    os.chown(mimeapps, user.pw_uid, user.pw_gid)
# Add file-content copying without replacing personal Thunar custom actions.
thunar_actions = Path(user.pw_dir) / '.config/Thunar/uca.xml'
if thunar_actions.exists():
    actions_tree = ET.parse(thunar_actions, parser=ET.XMLParser(
        target=ET.TreeBuilder(insert_comments=True)))
else:
    actions_tree = ET.ElementTree(ET.Element('actions'))
actions_root = actions_tree.getroot()
if actions_root.tag != 'actions':
    raise SystemExit(f'Unexpected Thunar custom actions format: {thunar_actions}')
action_ids = {action.findtext('unique-id') for action in actions_root.findall('action')}
changed = False
for action in ET.parse(HERE / 'thunar-actions.xml').getroot().findall('action'):
    if action.findtext('unique-id') not in action_ids:
        actions_root.append(action)
        changed = True
if changed:
    missing = [parent for parent in thunar_actions.parents if not parent.exists()]
    write(thunar_actions, ET.tostring(actions_root, encoding='unicode') + '\n', 0o600)
    for path in (thunar_actions, *missing):
        os.chown(path, user.pw_uid, user.pw_gid)
# Seed notification defaults without replacing the user's existing settings.
mako_config = Path(user.pw_dir) / '.config/mako/config'
if not mako_config.exists():
    write(mako_config, HERE.joinpath('mako.conf').read_text(), 0o600)
    for path in (mako_config, mako_config.parent, mako_config.parent.parent):
        os.chown(path, user.pw_uid, user.pw_gid)
install_notifications(user)
# Per-route state supplies the first-login default without changing other mics
# or forcing the level on subsequent logins. Existing saved levels win.
if seed_microphone_level(user):
    print('Seeded WIN Mini internal microphone at 10% (0 dB capture/boost).')
write('/etc/systemd/logind.conf.d/60-minion-power.conf', '''[Login]
# Fallback outside the graphical session; Sway owns lid handling while active.
HandleLidSwitch=suspend
HandleLidSwitchExternalPower=suspend
HandleLidSwitchDocked=suspend
IdleAction=ignore
''')
# A build that outgrows RAM and swap stalls the desktop for minutes, then the
# kernel's own OOM killer takes session daemons (including the lid inhibitor)
# before the culprit. earlyoom ends the largest process once available memory
# and free swap are both low, while the session still responds. The regex is
# matched against short process names; systemd expands $EARLYOOM_ARGS without
# shell quoting, so the value must contain no quotes or spaces inside arguments.
write('/etc/default/earlyoom', '''# Managed by Minion setup; see docs/power-controls.md.
# SIGTERM the largest process when available memory < 8% and free swap < 50%,
# SIGKILL at half those thresholds. Never pick the compositor or session services.
EARLYOOM_ARGS="-m 8 -s 50 -r 3600 --avoid (^|/)(systemd|systemd-.*|dbus-daemon|greetd|agreety|sway|swaybar|swayidle|swaylock|minion-.*|pipewire|wireplumber)$"
''')
# logind grants uinput access to the active local user, as used by common mappers.
# Do not grant access to all keyboards or add the user to the input group.
write('/etc/udev/rules.d/60-minion-gamepad-uinput.rules',
      'SUBSYSTEM=="misc", KERNEL=="uinput", OPTIONS+="static_node=uinput", TAG+="uaccess"\n')
write('/etc/udev/rules.d/60-minion-rear-buttons.rules',
      'SUBSYSTEM=="input", KERNEL=="event*", ATTRS{idVendor}=="2f24", ATTRS{idProduct}=="0135", ENV{ID_INPUT_KEYBOARD}=="1", TAG+="uaccess"\n')
write('/etc/modules-load.d/minion-gamepad.conf', 'uinput\n')
run('modprobe', 'uinput')
run('udevadm', 'control', '--reload-rules')
run('udevadm', 'trigger', '--action=add', '--subsystem-match=backlight')
run('udevadm', 'trigger', '--action=add', '--subsystem-match=misc', '--sysname-match=uinput')
run('udevadm', 'trigger', '--action=change', '--subsystem-match=input')
run('udevadm', 'settle')
for name in ('minion-gamepad', 'minion-workspaces', 'minion-screen-lock', 'minion-display-wake', 'minion-rear-buttons', 'minion-voice', 'minion-layout-popup', 'minion-battery-warnings'):
    write('/etc/systemd/user/' + name + '.service', HERE.joinpath(name + '.service').read_text())
# Root-level sampler: one fsynced line per minute, independent of the session,
# so an unlogged hardware cutoff still leaves a temperature/power history.
for name in ('minion-thermal-log.service', 'minion-thermal-log.timer'):
    write('/etc/systemd/system/' + name, HERE.joinpath(name).read_text())
write('/etc/logrotate.d/minion-thermal-log', HERE.joinpath('minion-thermal-log.logrotate').read_text())
write('/etc/greetd/config.toml', '''[terminal]
vt = 1
[default_session]
command = "agreety --cmd /usr/local/bin/minion-session"
user = "_greetd"
''')
write('/etc/systemd/system/greetd.service.d/tty.conf', '''[Unit]
After=getty@tty1.service
Conflicts=getty@tty1.service
''')
# Common Ubuntu PAM includes preserve password policy and logind registration.
# The Server login stack references removed pam_lastlog.so; don't inherit it.
for service in ('greetd', 'greetd-greeter'):
    write('/etc/pam.d/' + service, '''#%PAM-1.0
auth requisite pam_nologin.so
@include common-auth
@include common-account
session required pam_loginuid.so
session optional pam_keyinit.so force revoke
session required pam_limits.so
@include common-session
session required pam_env.so
session required pam_env.so envfile=/etc/default/locale
''')
write('/etc/xdg/xdg-desktop-portal/sway-portals.conf', '''[preferred]
default=gtk
org.freedesktop.impl.portal.ScreenCast=wlr
org.freedesktop.impl.portal.Screenshot=wlr
''')
write('/etc/systemd/user/minion-session.target', '''[Unit]
Description=Minion graphical session services
BindsTo=graphical-session.target
After=graphical-session.target
Wants=mako.service minion-polkit.service minion-idle.service minion-display-wake.service minion-rear-buttons.service minion-network-applet.service blueman-applet.service minion-gamepad.service minion-workspaces.service gammastep.service ssh-agent.service minion-voice.service minion-layout-popup.service
''')
# Extend older targets in /etc/xdg/systemd/user as well as fresh installations.
write('/etc/systemd/user/minion-session.target.d/battery.conf', '''[Unit]
Wants=minion-battery-warnings.service
''')
write('/etc/systemd/user/mako.service.d/session.conf', '''[Unit]
PartOf=minion-session.target
After=graphical-session.target
''')
for portal in ('xdg-desktop-portal', 'xdg-desktop-portal-gtk', 'xdg-desktop-portal-wlr'):
    write('/etc/systemd/user/' + portal + '.service.d/session.conf', '''[Unit]
PartOf=minion-session.target
After=graphical-session.target
''')
# The idle service holds the lid inhibitor. Whatever ends it, including the
# kernel OOM killer, hands lid closes to logind's suspend fallback, so it always
# comes back; the session target still stops it with the session.
services = {
    'polkit': ('/usr/libexec/polkit-mate-authentication-agent-1', 'on-failure'),
    'idle': ('/usr/bin/systemd-inhibit --what=handle-lid-switch --mode=block --who=minion-idle --why=Session-lid-policy /usr/local/bin/minion-idle', 'always'),
    'network-applet': ('/usr/bin/nm-applet', 'on-failure'),
}
for name, (command, restart) in services.items():
    write('/etc/systemd/user/minion-' + name + '.service', f'''[Unit]
Description=Minion {name}
PartOf=minion-session.target
After=graphical-session.target
[Service]
ExecStart={command}
Restart={restart}
RestartSec=3
''')
# Prefer packaged applet/night-light units and remove their older replacements.
for name in ('blueman-applet', 'gammastep'):
    write('/etc/systemd/user/' + name + '.service.d/60-minion-session.conf',
          HERE.joinpath(name + '-session.conf').read_text())
for directory in ('/etc/systemd/user', '/etc/xdg/systemd/user'):
    for name in ('minion-bluetooth-applet', 'minion-night-light'):
        (Path(directory) / (name + '.service')).unlink(missing_ok=True)
# The indicator starts its own Gammastep process; our launcher supplies the UI.
run('systemctl', '--global', 'disable', 'gammastep-indicator.service')
run('systemctl', '--global', 'mask', 'gammastep-indicator.service')
# Docker owns these virtual interfaces. Letting NetworkManager assume their
# connections makes nm-applet announce normal container cleanup as a disconnect.
# Match Docker's default bridge names without excluding unrelated named bridges.
write('/etc/NetworkManager/conf.d/90-minion-docker.conf', '''[device-minion-docker]
match-device=interface-name:docker0;interface-name:br-????????????;interface-name:veth*
managed=0
''')
# Merge the renderer through Netplan; retain existing interface matches/DHCP.
write('/etc/netplan/90-minion-renderer.yaml', 'network:\n  version: 2\n  renderer: NetworkManager\n', 0o600)
run('netplan', 'generate')
# A Server installation leaves networkd enabled. Restarting that unused backend
# during upgrades removed the VM's address while NM still showed 'connected'.
# Retain networkd when any explicitly configured Netplan interface needs it.
if not list(Path('/run/systemd/network').glob('*netplan*')):
    run('systemctl', 'disable', *([] if args.defer_activation else ['--now']), 'systemd-networkd-wait-online.service',
        'systemd-networkd.service', 'systemd-networkd.socket')
run('systemctl', 'daemon-reload')
run('systemctl', 'enable', 'NetworkManager.service', 'bluetooth.service', 'greetd.service', 'upower.service', 'minion-thermal-log.timer', 'earlyoom.service')
run('systemctl', 'set-default', 'graphical.target')
if args.defer_activation:
    print('Desktop configured. Reboot to activate networking and password-authenticated login.')
    raise SystemExit(0)
# Start/apply only after package/config writes. Existing SSH remains a fallback.
run('systemctl', 'start', 'NetworkManager.service', 'bluetooth.service')
run('nmcli', 'general', 'reload', 'conf')
run('systemctl', 'restart' if battery_changed else 'start', 'upower.service')
run('systemctl', 'start', 'minion-thermal-log.timer')
run('systemctl', 'restart', 'earlyoom.service')
run('netplan', 'apply')
run('nm-online', '--quiet', '--wait-for-startup', '--timeout=60')
# On a first renderer transition NM can retain an assumed external connection
# with only link-local IPv6. Activate its existing compatible Netplan profile;
# never create a guessed connection or replace a normal active user profile.
profiles = {}
for path in Path('/run/NetworkManager/system-connections').glob('netplan-*.nmconnection'):
    config = configparser.ConfigParser(interpolation=None)
    config.read(path)
    if config.getboolean('connection', 'autoconnect', fallback=True):
        profile_id = config.get('connection', 'id')
        uuid = subprocess.check_output(['nmcli', '-g', 'connection.uuid', 'connection',
                                       'show', 'id', profile_id], text=True).strip()
        profiles[uuid] = config.getint('connection', 'autoconnect-priority', fallback=0)
devices = subprocess.check_output(['nmcli', '-t', '-f', 'DEVICE,STATE', 'device'], text=True)
for line in devices.splitlines():
    device, state = line.split(':', 1)
    if '(externally)' not in state:
        continue
    available = subprocess.check_output(['nmcli', '-g', 'CONNECTIONS.AVAILABLE-CONNECTIONS',
                                       'device', 'show', device], text=True)
    compatible = [line.split(' | ', 1)[0].strip() for line in available.splitlines()]
    candidates = [uuid for uuid in compatible if uuid in profiles]
    if candidates:
        selected = max(candidates, key=lambda uuid: profiles[uuid])
        run('nmcli', '--wait', '60', 'connection', 'up', 'uuid', selected, 'ifname', device)
run('nm-online', '--quiet', '--timeout=60')
print('Desktop configured. Reboot to start the password-authenticated session.')
