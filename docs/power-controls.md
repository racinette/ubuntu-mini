# Handheld power controls

Ordinary `sudo ./setup.sh` installs [Handheld Daemon (HHD)](https://github.com/hhd-dev/hhd) and its desktop interface, then enables and starts `minion-hhd.service`. Open **Handheld Daemon** from the application launcher (Super+D), or run `minion-hhd-ui` in a terminal. Startup, signing-key enrollment, module loading, selected AC/battery power targets and firmware cooling were checked on the GPD WIN Mini 2023 with Ryzen 7 7840U; see the [current status and limits](validation-plan.md).

Only HHD's bundled Adjustor power plugin is loaded. Minion's gamepad navigation, shortcuts and text selection continue to use its existing mapper; HHD controller emulation, input-hiding rules, gyro handling and Steam overlay integration are not installed or enabled by this component.

The first installation explicitly disables TDP overrides, AMD energy management and power-profiles-daemon emulation. Firmware cooling and the existing power policy remain in effect. Enable the relevant controls in HHD when testing on the handheld. Availability depends on the detected device, firmware and kernel drivers: installing the application does not establish that every Motion Assistant feature works. Fan controls and gyro support are separate hardware checks; no custom fan curve or experimental kernel driver is installed.

HHD stores settings and profiles under `/etc/hhd/`. Existing settings are preserved when setup is rerun, including any overrides you have subsequently enabled. The API listens on localhost port 5335 and requires a token; the desktop interface reads the local token automatically. Local desktop users can operate these privileged power controls.

The installer pins HHD 4.1.12 (including Adjustor) and HHD UI 3.4.2 in `setup/hhd/artifacts.json`, verifies downloads with SHA-256 and caches them in `/var/cache/minion/hhd/`. Native Python dependencies come from Ubuntu APT; HHD uses an isolated runtime with access to those packages. The UI is extracted once into a root-owned directory, with the standard Chromium sandbox helper, so launching needs no FUSE mount. Installed files live under `/usr/local/lib/minion-hhd/`, independently of the checkout. The shell/browser `--asset-dir` and `--asset-url` options do not redirect HHD downloads.

Ubuntu's `acpi-call-dkms` package and matching HWE headers are installed for the ACPI power backend. Setup tests loading `acpi_call` on the running kernel. If Secure Boot is enabled and the module's matching local signing certificate is not enrolled, interactive setup starts an enrollment password prompt. Unattended setup prints the enrollment command instead. Already enrolled or pending keys are retained; a mismatched certificate is not offered. Setup keeps Secure Boot enabled and leaves boot-screen confirmation and reboot to you. A module-load failure is reported without preventing desktop installation; a newly installed kernel may need a reboot before the module is available. Fan-driver availability also remains an on-device check.

## Secure Boot module enrollment

On the WIN Mini, `sudo modprobe acpi_call` initially failed with `Key was rejected by service`: DKMS had signed the module, but the local signing certificate was not enrolled. Enrolling the existing certificate allowed the module to load with Secure Boot still enabled. Check your own device before requesting enrollment:

```bash
mokutil --sb-state
modinfo -F signer acpi_call
mokutil --test-key /var/lib/shim-signed/mok/MOK.der
sudo modprobe acpi_call
```

If setup already queued enrollment, continue with the reboot instructions below. Otherwise, if the module is signed with the local Ubuntu DKMS key and that certificate is not enrolled, request enrollment:

```bash
sudo mokutil --import /var/lib/shim-signed/mok/MOK.der
```

Enter your sudo password if prompted, then choose and confirm a temporary enrollment password. Save your work and reboot. At the blue MOK screen, press a key if a countdown appears, then use the physical keyboard to choose **Enroll MOK → Continue → Yes**, enter the temporary password and choose **Reboot**. Verify the certificate identity when offered. Enrollment trusts modules signed by this key; setup can queue the request, but boot-screen confirmation requires your physical approval. See [Ubuntu's Secure Boot guidance](https://documentation.ubuntu.com/security/security-features/platform-protections/secure-boot/).

After returning to Ubuntu, repeat `mokutil --test-key` and `sudo modprobe acpi_call`, then check `lsmod | rg '^acpi_call '`. Enrollment and loading establish module acceptance; testing requested power limits against hardware readback remains a separate check. Missing certificate files or a different module signer need investigation before following this procedure. Keep signing keys and enrollment passwords private.

To inspect or stop the service:

```bash
systemctl status minion-hhd.service
journalctl -u minion-hhd.service -b
sudo systemctl disable --now minion-hhd.service
```

Stopping HHD prevents further overrides; it does not promise to restore every firmware value already written. For a clean baseline, disable the relevant controls in HHD and reboot. Rerunning setup enables the service again and retains its settings.

## Low-battery protection

Setup configures UPower to warn at **20%**, report a critical battery at **10%**,
and initiate a normal **shutdown at 5%**, using percentage rather than estimated
runtime. This leaves more reserve than Ubuntu's original 2% action threshold.
Shutdown closes programs; save your work when a warning appears. Hibernation is
not configured on this encrypted, Secure Boot device.

`minion-battery-warnings.service` follows UPower's aggregate system-battery
warning level in the graphical session. The 20% popup lasts 15 seconds; urgent
10% and shutdown-pending popups remain until dismissed or charging resumes.
Each severity appears once per discharge, replacing the previous popup. Charging
clears the alert and rearms warnings. Headphone/controller batteries are ignored.

UPower handles the power action independently of the session, notification
service, display state and Keep awake setting. UPower 1.90.3 waits approximately
20 seconds after reaching its action level; connecting power before the action
runs cancels the pending action. Battery estimates can be inaccurate, so a
percentage policy cannot guarantee protection against a sudden hardware cutoff.
The [UPower interface](https://upower.freedesktop.org/docs/UPower/) exposes the
available critical action and system battery state.

The five policy keys in `/etc/UPower/UPower.conf` are managed by setup; unrelated
settings and comments are retained and the previous file is included in the
setup configuration backup. Setup enables `upower.service` at boot. A normal
desktop setup reloads changed policy; deferred setup leaves activation for reboot.
Inspect the installed services with:

```sh
upower --dump
systemctl status upower.service
systemctl --user status minion-battery-warnings.service
```

## Thermal log

`minion-thermal-log.timer` runs a root-level sampler every minute, independently of
the desktop session, lid state and HHD. Each sample appends one fsynced line to
`/var/log/minion/thermal.log`, so a history survives an abrupt power cutoff that
leaves nothing in the journal. The log is rotated weekly by logrotate and twelve
compressed weeks are kept; a week is roughly 2 MB.

Each line starts with a local timestamp, then summary fields, then every readable
hwmon temperature channel after a `|` separator:

```text
2026-11-12T09:40:00+03:00 cpu=45.0 gpu=43.0 ssd=47.0 ppt=5.0 fan=5158 mhz=2400 load=0.40 ac=1 bat=100/Full batw=0.0 memavail=27000 | k10temp/Tctl=45.0 amdgpu/edge=43.0 nvme/Composite=47.0 iwlwifi_1/temp1=51.0 acpitz/temp1=20.0
```

`cpu`, `gpu` and `ssd` use the same channel preferences as the bar: `Tdie` over
`Tctl`, GPU edge and NVMe composite, in °C. `ppt` is the APU package power in
watts reported by the GPU driver, `fan` is the first hwmon fan in RPM, `mhz` is the
mean current CPU clock, `load` is the one-minute load average, `ac` is charger
presence, `bat` is the system battery percentage and status, `batw` its reported
power in watts, and `memavail` is MemAvailable in MiB. Absent or implausible
readings omit their field rather than printing a placeholder. The sampler reads
sysfs only; it installs no sensor package and performs no fan or power control.

After an unexplained shutdown, read the last lines before the gap:

```sh
tail -n 40 /var/log/minion/thermal.log
minion-thermal-log --print
systemctl list-timers minion-thermal-log.timer
```

## Memory protection

Setup installs Ubuntu's `earlyoom` package and enables `earlyoom.service` at boot.
A build or test run that outgrows the 30 GB of RAM and the 8 GB swap file first
stalls the desktop for minutes of swap thrashing; the kernel's own OOM killer then
acts late and takes whatever is cheapest, which on 2026-11-26 included PipeWire,
the user `systemd` instance and `minion-idle.service`. Losing that service releases
the lid inhibitor, and logind's suspend fallback put the device to sleep while
Keep awake was on. Every later lid close suspended as well.

earlyoom watches available memory and free swap several times a second. Only when
**both** are low, available memory under 8% and free swap under 50% of the total,
it sends SIGTERM to the process with the highest kernel OOM score, normally the
one holding the most memory. If pressure keeps growing, it sends SIGKILL at 4% and
25%. `/etc/default/earlyoom` carries the policy; the `--avoid` pattern keeps it from
choosing systemd, D-Bus, greetd, Sway and its helpers, PipeWire or any `minion-*`
service, so a runaway compiler or test runner dies and the session stays usable.
Victims are logged to the journal, together with an hourly memory report.

This protects the desktop, not the workload: the build loses one process. Builds
that need more memory than the device has should run with fewer parallel jobs or
inside their own limit, for example `systemd-run --user --scope -p MemoryMax=20G`.
Inspect the daemon and recent kills with:

```sh
systemctl status earlyoom.service
journalctl -u earlyoom.service -g 'sending'
```

## Bottom bar

The power block reads HHD's authenticated localhost API every five seconds, without sudo or configuration writes. `Auto` means its TDP override is disabled; `Limit 15W` is its configured steady APU target, not measured consumption or confirmation that the firmware applied it. The detailed skin/STAPM target takes precedence over the quick-access slider. An unavailable daemon or unready backend shows `Power ?`; enabled controls without a supported target show `Limit ?`. Left-click opens HHD; right-click explains the current power label.

The adjacent temperature block reads kernel sensor files independently of HHD, so readings can remain available when the daemon is stopped. A fully populated example is `CPU65° GPU58° SSD40° Bat32°`. Missing categories disappear; with no usable sensors, the whole temperature block disappears. A short CPU/control-temperature form is available when Sway needs to fit the bar into less space.

CPU summaries prefer `Tdie`; `Ctl` identifies the `Tctl` cooling-control reading when only that is available. GPU summaries prefer the edge channel, and SSD summaries prefer the NVMe composite channel. For several devices, the summary uses the hottest preferred channel. Battery temperature is included only when the system battery exports it. These labels follow the kernel's [AMD CPU sensor documentation](https://docs.kernel.org/hwmon/k10temp.html), [AMD GPU interfaces](https://docs.kernel.org/gpu/amdgpu/thermal.html) and [power-supply ABI](https://www.kernel.org/doc/Documentation/ABI/testing/sysfs-class-power).

Click the temperature block to list all readable hwmon channels with their original driver/channel labels and temperatures to one decimal place. This includes additional CPU, GPU junction/memory, SSD internal, ACPI, wireless or board channels if exported. Unknown channels retain their actual labels rather than being assigned to a guessed component; if there are only unknown channels, the bar shows the hottest as `Temp`. Equal values from distinct channels are retained, while duplicate sysfs aliases are removed. CPU and integrated GPU readings can describe the same APU package; the display does not imply separate physical chips.

Readings refresh every five seconds. Disabled/faulted sensors, unreadable or malformed files and implausible handheld temperatures are omitted; class paths are rediscovered to handle driver changes and resume. The implementation uses the kernel's [hwmon units and labels](https://docs.kernel.org/hwmon/sysfs-interface.html), converting millidegrees for hwmon and tenths of a degree for battery readings. No probing, calibration, fan control or additional sensor package is installed. Available channels and automatic fan response were observed during CPU and OpenGL load tests; behavior across every resume/firmware state remains outside those results.
