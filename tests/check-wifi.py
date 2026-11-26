#!/usr/bin/env python3
"""Check the Wi-Fi picker's network parsing, menu layout and connection flow without touching the host."""
import configparser
import importlib.machinery
import importlib.util
from pathlib import Path
import subprocess
from unittest.mock import call, patch

PROJECT = Path(__file__).resolve().parents[1]
DESKTOP = PROJECT / 'setup/desktop'


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def completed(stdout='', returncode=0, stderr=''):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


wifi = load('wifi', DESKTOP / 'minion-wifi')

# Terse nmcli output: SSIDs may contain colons and spaces; hidden networks are skipped;
# the strongest access point per SSID wins, the connected one comes first.
listing = '''*:59:WPA1 WPA2:KB18
 :100:WPA1 WPA2:K13A
 :57::byfly WIFI
 :40:WPA2:Cafe: "Guest"
 :70:WPA2:Cafe: "Guest"
 :90::
 :bad:WPA2:Broken
'''
networks = wifi.parse_networks(listing)
assert [network['ssid'] for network in networks] == ['KB18', 'K13A', 'Cafe: "Guest"', 'byfly WIFI', 'Broken']
assert networks[0]['connected'] and networks[0]['secured'] and networks[0]['signal'] == 59
assert networks[2]['signal'] == 70 and networks[2]['secured']
assert not networks[3]['secured'] and networks[4]['signal'] == 0

entries = wifi.menu_entries(networks, {'ZTE', 'Cafe: "Guest"'})
labels = [label for label, _ in entries]
assert labels[0].startswith('* KB18') and 'connected, secured' in labels[0]
assert 'saved, secured' in labels[2] and labels[3].endswith('open')
assert labels[-3:] == [wifi.RESCAN, wifi.RADIO_OFF, wifi.EDITOR]
assert all(action[0] == 'connect' for _, action in entries[:5])
assert [label for label, _ in wifi.menu_entries([], set(), radio_enabled=False)] == [wifi.RADIO_ON, wifi.EDITOR]
# Labels stay unique so the chosen line maps back to exactly one action.
assert len(set(labels)) == len(labels)

# Selecting an entry connects; cancelling the menu does nothing.
with patch.object(wifi.subprocess, 'run') as run:
    run.return_value = completed(labels[1] + '\n')
    assert wifi.choose(entries, 'Wi-Fi > ') == ('connect', networks[1])
    assert run.call_args.kwargs['input'] == '\n'.join(labels) + '\n'
    assert '--dmenu' in run.call_args.args[0] and run.call_args.args[0][-1] == '--prompt=Wi-Fi > '
    run.return_value = completed('', returncode=2)
    assert wifi.choose(entries, 'Wi-Fi > ') is None

# Saved and open networks connect directly; new secured networks ask for a password
# in fuzzel's masked mode, and a cancelled or short password never reaches nmcli.
with patch.object(wifi, 'nmcli') as nmcli, patch.object(wifi, 'notify') as notify, \
        patch.object(wifi, 'ask_password') as ask:
    nmcli.return_value = completed()
    wifi.connect(networks[1], {'K13A'})
    assert nmcli.call_args == call('device', 'wifi', 'connect', 'K13A', timeout=90)
    assert not ask.called and notify.call_args.args == ('Wi-Fi', 'Connected to K13A')
    wifi.connect(networks[3], set())
    assert nmcli.call_args == call('device', 'wifi', 'connect', 'byfly WIFI', timeout=90) and not ask.called
    nmcli.reset_mock()
    ask.return_value = None
    wifi.connect(networks[1], set())
    assert not nmcli.called
    ask.return_value = 'short'
    wifi.connect(networks[1], set())
    assert not nmcli.called and 'at least 8 characters' in notify.call_args.args[1]
    ask.return_value = 'correct horse'
    wifi.connect(networks[1], set())
    assert nmcli.call_args == call('device', 'wifi', 'connect', 'K13A', 'password', 'correct horse', timeout=90)
    nmcli.return_value = completed(returncode=4, stderr='Error: Connection activation failed: Secrets were required, but not provided.\n')
    wifi.connect(networks[1], set())
    assert notify.call_args.args[1] == 'Could not connect to K13A: Wrong password or authentication failed.'
    assert notify.call_args.kwargs == {'urgent': True}
    nmcli.reset_mock()
    wifi.connect(networks[0], set())
    assert not nmcli.called and notify.call_args.args[1] == 'Already connected to KB18'

with patch.object(wifi.subprocess, 'run') as run:
    run.return_value = completed('secret\n')
    assert wifi.ask_password('K13A') == 'secret'
    arguments = run.call_args.args[0]
    assert '--password' in arguments and '--dmenu' in arguments and arguments[-1] == '--prompt=Password for K13A: '
    assert run.call_args.kwargs['input'] == ''

# Saved SSIDs come from the profiles' wireless settings, not their names.
responses = {('-f', 'UUID,TYPE', 'connection', 'show'): completed('1:802-11-wireless\n2:802-11-wireless\n3:tun\n'),
             ('-g', '802-11-wireless.ssid', 'connection', 'show', 'uuid', '1'): completed('KB18\n'),
             ('-g', '802-11-wireless.ssid', 'connection', 'show', 'uuid', '2'): completed('Cafe: "Guest"\n')}
with patch.object(wifi, 'nmcli', side_effect=lambda *arguments, **options: responses[arguments]):
    assert wifi.saved_ssids() == {'KB18', 'Cafe: "Guest"'}

# The menu loop: Rescan shows the list again with a forced scan, a radio toggle
# re-evaluates, choosing a network connects once, and the editor is a fallback.
with patch.object(wifi, 'nmcli') as nmcli, patch.object(wifi, 'scan') as scan, patch.object(wifi, 'saved_ssids', return_value=set()), \
        patch.object(wifi, 'choose') as choose, patch.object(wifi, 'connect') as connect, patch.object(wifi, 'editor') as editor:
    nmcli.return_value = completed('enabled\n')
    scan.return_value = networks
    choose.side_effect = [('rescan', None), ('connect', networks[1])]
    wifi.run_menu()
    assert [c.args[0] for c in scan.call_args_list] == [False, True]
    connect.assert_called_once_with(networks[1], set())
    nmcli.reset_mock()
    nmcli.side_effect = [completed('disabled\n'), completed(), completed('enabled\n')]
    choose.side_effect = [('radio', 'on'), ('editor', None)]
    scan.reset_mock()
    wifi.run_menu()
    assert nmcli.call_args_list[1] == call('radio', 'wifi', 'on') and scan.call_args.args == (True,)
    editor.assert_called_once_with()

# Installation: the script, the launcher entry and the bar click all point at the picker.
provision = (PROJECT / 'setup/desktop/provision.py').read_text()
assert "'minion-wifi'" in provision and "minion-wifi.desktop" in provision
entry = configparser.ConfigParser(interpolation=None)
entry.read(DESKTOP / 'minion-wifi.desktop')
assert entry['Desktop Entry']['Exec'] == 'minion-wifi' and entry['Desktop Entry']['Type'] == 'Application'
assert "Popen(['minion-wifi']" in (DESKTOP / 'minion-status').read_text()

print('Wi-Fi picker checks passed: parsing, menu layout, selection, password flow, saved profiles, menu loop and installation.')
