#!/usr/bin/env python3
"""Check thermal-log sampling, durable appends and installation wiring without host changes."""
import ast
import configparser
from datetime import datetime, timedelta, timezone
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
DESKTOP = PROJECT / 'setup/desktop'


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def fields(line):
    summary, _, detail = line.partition(' | ')
    stamp, *pairs = summary.split(' ')
    return stamp, dict(pair.split('=', 1) for pair in pairs), dict(pair.split('=', 1) for pair in detail.split()) if detail else {}


def sampling_checks(thermal, root):
    hwmon, supplies, cpus, proc = (root / name for name in ('hwmon', 'supplies', 'cpus', 'proc'))
    for directory in (hwmon, supplies, cpus, proc):
        directory.mkdir()

    def device(name, driver, **files):
        directory = hwmon / name
        directory.mkdir(exist_ok=True)
        (directory / 'name').write_text(driver + '\n')
        for key, value in files.items():
            (directory / key).write_text(str(value) + '\n')
        return directory

    # Nothing readable yields a bare timestamp and no separator.
    now = datetime(2026, 11, 12, 1, 45, tzinfo=timezone(timedelta(hours=3)))
    line = thermal.sample(hwmon, supplies, cpus, proc, now=now)
    assert line == '2026-11-12T01:45:00+03:00', line

    device('hwmon0', 'k10temp', temp1_input=45125, temp1_label='Tctl', temp2_input=43000, temp2_label='Tdie')
    device('hwmon1', 'amdgpu', temp1_input=43000, temp1_label='edge', temp2_input=60000, temp2_label='junction',
           power1_average=5014000, power1_input=8173000, power1_label='PPT')
    device('hwmon2', 'nvme', temp1_input=47000, temp1_label='Composite', temp2_input=49000, temp2_label='Sensor 1')
    device('hwmon3', 'acpitz', temp1_input=20000)
    device('hwmon4', 'gpdfan', fan1_input=5158)
    device('hwmon5', 'iwlwifi_1', temp1_input=51000)
    # Faulted, disabled, malformed and implausible channels are skipped entirely.
    device('hwmon6', 'bad', temp1_input=99000, temp1_fault=1, temp2_input=98000, temp2_enable=0,
           temp3_input='abc', temp4_input=200000, fan1_input=-5)
    (cpus / 'cpu0/cpufreq').mkdir(parents=True); (cpus / 'cpu0/cpufreq/scaling_cur_freq').write_text('4000000\n')
    (cpus / 'cpu1/cpufreq').mkdir(parents=True); (cpus / 'cpu1/cpufreq/scaling_cur_freq').write_text('2000000\n')
    (cpus / 'cpu2/cpufreq').mkdir(parents=True); (cpus / 'cpu2/cpufreq/scaling_cur_freq').write_text('junk\n')
    (proc / 'loadavg').write_text('10.50 14.59 16.46 8/1177 1033999\n')
    (proc / 'meminfo').write_text('MemTotal:       31457280 kB\nMemAvailable:   13860564 kB\n')
    for name, values in {'ACAD': dict(type='Mains', online=1),
                         'BAT0': dict(type='Battery', capacity=100, status='Full', power_now=0),
                         'hidpp_battery_0': dict(type='Battery', scope='Device', capacity=50, status='Discharging')}.items():
        (supplies / name).mkdir()
        for key, value in values.items():
            (supplies / name / key).write_text(str(value) + '\n')

    stamp, summary, detail = fields(thermal.sample(hwmon, supplies, cpus, proc, now=now))
    assert stamp == '2026-11-12T01:45:00+03:00'
    assert summary == {'cpu': '43.0', 'gpu': '43.0', 'ssd': '47.0', 'ppt': '5.0', 'fan': '5158', 'mhz': '3000',
                       'load': '10.50', 'ac': '1', 'bat': '100/Full', 'batw': '0.0', 'memavail': '13535'}, summary
    assert detail == {'k10temp/Tctl': '45.1', 'k10temp/Tdie': '43.0', 'amdgpu/edge': '43.0', 'amdgpu/junction': '60.0',
                      'nvme/Composite': '47.0', 'nvme/Sensor_1': '49.0', 'acpitz/temp1': '20.0',
                      'iwlwifi_1/temp1': '51.0'}, detail

    # Without Tdie the control temperature stands in; without an average the instantaneous power does.
    (hwmon / 'hwmon0/temp2_input').unlink()
    (hwmon / 'hwmon1/power1_average').unlink()
    (supplies / 'ACAD/online').write_text('0\n')
    (supplies / 'BAT0/status').write_text('Discharging\n')
    (supplies / 'BAT0/power_now').write_text('18250000\n')
    _, summary, _ = fields(thermal.sample(hwmon, supplies, cpus, proc, now=now))
    assert summary['cpu'] == '45.1' and summary['ppt'] == '8.2'
    assert summary['ac'] == '0' and summary['bat'] == '100/Discharging' and summary['batw'] == '18.2'

    # Real sysfs is read-only for the sampler; the line is well formed whatever the host exports.
    live = thermal.sample()
    datetime.fromisoformat(live.split(' ')[0])
    assert '\n' not in live


def append_checks(thermal, root):
    log = root / 'log/minion/thermal.log'
    synced = []
    with patch.object(thermal.os, 'fsync', side_effect=lambda fd: synced.append(fd)):
        thermal.append('first line', log)
        thermal.append('second line', log)
    assert log.read_text() == 'first line\nsecond line\n'
    assert len(synced) == 2 and (log.stat().st_mode & 0o777) == 0o644 & ~_umask()
    # --print never touches the log.
    with patch.object(thermal, 'sample', return_value='sampled'), patch('builtins.print') as shown:
        thermal.main(['--print', '--log', str(root / 'untouched.log')])
    shown.assert_called_once_with('sampled')
    assert not (root / 'untouched.log').exists()
    with patch.object(thermal, 'sample', return_value='sampled'):
        thermal.main(['--log', str(root / 'written.log')])
    assert (root / 'written.log').read_text() == 'sampled\n'


def _umask():
    current = os.umask(0)
    os.umask(current)
    return current


def installation_checks():
    service = configparser.ConfigParser(interpolation=None)
    service.optionxform = str
    service.read_string((DESKTOP / 'minion-thermal-log.service').read_text())
    assert service['Service']['Type'] == 'oneshot'
    assert service['Service']['ExecStart'] == '/usr/local/bin/minion-thermal-log'
    assert service['Service']['LogsDirectory'] == 'minion'  # Grants /var/log/minion under ProtectSystem=strict.
    assert service['Service']['ProtectSystem'] == 'strict'
    timer = configparser.ConfigParser(interpolation=None)
    timer.optionxform = str
    timer.read_string((DESKTOP / 'minion-thermal-log.timer').read_text())
    assert timer['Timer']['OnCalendar'] == 'minutely' and timer['Install']['WantedBy'] == 'timers.target'
    rotation = (DESKTOP / 'minion-thermal-log.logrotate').read_text()
    assert rotation.startswith('/var/log/minion/thermal.log {') and 'weekly' in rotation and 'rotate 12' in rotation
    assert 'copytruncate' not in rotation  # The sampler reopens the file per write, so rename rotation is safe.

    tree = ast.parse((DESKTOP / 'provision.py').read_text())
    written, enabled, started, scripts = [], [], [], []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
            continue
        if node.func.id == 'write' and node.args and isinstance(node.args[0], ast.Constant):
            written.append(node.args[0].value)
        if node.func.id == 'write' and node.args and isinstance(node.args[0], ast.BinOp):
            scripts.append(ast.unparse(node.args[0]))
        if node.func.id == 'run' and all(isinstance(a, ast.Constant) for a in node.args):
            values = [a.value for a in node.args]
            if values[:2] == ['systemctl', 'enable']:
                enabled.extend(values[2:])
            if values[:2] == ['systemctl', 'start']:
                started.extend(values[2:])
    assert '/etc/logrotate.d/minion-thermal-log' in written
    assert "'/etc/systemd/system/' + name" in scripts and "'/usr/local/bin/' + name" in scripts
    loops = [ast.literal_eval(node.iter) for node in ast.walk(tree)
             if isinstance(node, ast.For) and isinstance(node.iter, ast.Tuple)
             and all(isinstance(element, ast.Constant) for element in node.iter.elts)]
    assert any('minion-thermal-log' in names for names in loops)
    assert any({'minion-thermal-log.service', 'minion-thermal-log.timer'} <= set(names) for names in loops)
    assert 'minion-thermal-log.timer' in enabled and 'minion-thermal-log.timer' in started


def main():
    thermal = load('thermal_log', DESKTOP / 'minion-thermal-log')
    with tempfile.TemporaryDirectory(prefix='minion-thermal-test-') as temporary:
        sampling_checks(thermal, Path(temporary))
        append_checks(thermal, Path(temporary))
    installation_checks()
    print('Thermal log checks passed')


if __name__ == '__main__':
    main()
