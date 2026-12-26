# TB522FU SSC service for Arch Linux ARM

This host build leaves upstream Meson targets intact. It exports only the required
files from linux-msm/hexagonrpc 3702396f3ef64a9e56af3aabc4d926f7007dd7ea,
checks and applies ssc.patch, then builds the dedicated service with libhexagonrpc
linked in. The patch incorporates the [Y900 SSC changes](https://github.com/KIDult2226/y900-porting/blob/dc620cf/packages/gaze-y900/hexagonrpc-gaze-camera.patch)
and adapts the newer registry mappings, file operations, RPC buffers and entry
point. The optional trace.patch adds rate-limited event counts and error codes
for diagnosis. Regular daemon errors may include requested file names.

**Board status** — before reboot, QRTR discovered the registry but missed the
accelerometer and light sensor. After reboot with 254 local state files and
the QRD profile, both produced measurements. The camera handshake and gaze
SUIDs were also present. Adding the device's OG0VE slot 4 profile let the
user service enter `streaming` with the standard daemon. This confirms session
setup only. Verify gaze accuracy, screen inhibition and desktop policy separately.

## Rebuild on a computer

Use a full clone containing the pinned commit, Git, Python 3.11 and Zig 0.14.1.
The only Python dependencies are in the standard library. The tested Windows
x86-64 [Zig archive](https://ziglang.org/download/0.14.1/zig-x86_64-windows-0.14.1.zip)
has SHA-256 554f5378228923ffd558eac35e21af020c73789d87afeabf4bfd16f2e6feed2c.
Verify the tool before extraction and keep it inside the project.

Run in the workspace containing components/hexagonrpc. Adjust the local Zig path
to match the extracted SDK. Use a fresh output directory for each build.

~~~powershell
$tool = ".\tools\zig-x86_64-windows-0.14.1\zig.exe"
$src = ".\components\hexagonrpc\contrib\tb522fu"
$work = "$PWD\tmp\ssc-rebuild"
New-Item -ItemType Directory -Path $work -Force | Out-Null
$env:TEMP = $env:TMP = $work
$env:ZIG_GLOBAL_CACHE_DIR = "$work\zig-global"
$env:ZIG_LOCAL_CACHE_DIR = "$work\zig-local"
python -B "$src\build.py" --zig $tool --out "$work\packages" --trace
if ($LASTEXITCODE -ne 0) { throw "SSC build failed" }
python -B "$src\test_packages.py" --out "$work\packages" --trace
if ($LASTEXITCODE -ne 0) { throw "SSC checks failed" }
Get-FileHash -Algorithm SHA256 "$work\packages\*.pkg.tar.gz"
~~~

Omit --trace from both commands for just the daemon and platform files.
The tool compares executable hashes against the reviewed Windows builds before
packaging. When changing code or toolchain, inspect the new ELF, test the change
and update the expected digests and package versions together. The rebuilt
packages use gzip, include .MTREE and default to the current commit timestamp
(or SOURCE_DATE_EPOCH). The deployed daemon archive originally used zstd.
Compare payloads independently of package metadata and compression.

## On the tablet

Check architecture, /etc/tb522fu/board, kernel and module compatibility first.
The bundled profile only fits soc_id 639 and Qualcomm platform 11 (QRD),
subtype 0 (QRD), version 131072. Check against the actual board before use.
The five LF-terminated sysfs values are read-only. No other SoC fields are
exported. See the [Qualcomm sysfs format](https://android.googlesource.com/kernel/msm/+/ccc65019619064cafef389aeb100606292186753/drivers/soc/qcom/socinfo.c).

Install the separately prepared `tb522fu-sensors` package from this device first.
The companion y900-porting tree contains the recipes under
`packages/tb522fu-sensors/` and `packages/tb522fu-aon-og0ve/`. For SensorProxy,
use libssc and an SSC-enabled iio-sensor-proxy with the standard light rule
and `configs/y900/system/etc/udev/rules.d/81-mojito-ssc-accel.rules` from that
tree. Confirm the acceleration matrix and sensor tags before testing rotation.
The service expects sensors/config/json.lst, its vendor JSON files and
sensors/sns_reg.conf under /usr/share/qcom/sm8750/Lenovo/TB522FU.
The provided dsp/adsp and vendor/lib64/camera directories contain no firmware.
Only /var/lib/tb522fu-ssc is writable through the DSP mappings. Use an audited
local Linux copy of the device's own registry state, with root ownership,
0700 directories, 0600 regular files and no symlinks or hard links.
Keep Android persist read-only. Never distribute this state.

| Android path below /mnt/vendor/persist/sensors/registry | Linux path below /var/lib/tb522fu-ssc |
| --- | --- |
| registry/ | registry/ |
| parsed_file_list.csv | parsed_file_list.csv |
| sns_reg_version | sns_reg_version |

Verify transferred hashes and install only the selected packages. These local
packages are unsigned. Keep the existing package verification policy. Run
the tablet commands in an authorized root shell. Stop on unexpected results.

~~~sh
set -eu
test "$(uname -m)" = aarch64 && grep -Fxq lenovo-tb522fu /etc/tb522fu/board || exit 1
modprobe -n -v fastrpc
pacman -U ./tb522fu-hexagonrpcd-*.pkg.tar.gz ./tb522fu-ssc-socinfo-*.pkg.tar.gz
systemctl daemon-reload
systemd-analyze verify tb522fu-ssc-prepare.service tb522fu-hexagonrpcd.service
~~~

**Before the first service start**, follow the companion sensor recipe. Use
a verified temporary copy of `packages/tb522fu-sensors/seed_registry.py` on the
tablet. The unit creates a state directory automatically, even when the seed
is missing. Its mapping check cannot prove that the registry is populated.
If the state already exists, skip initialization and verify its provenance and
contents locally. Do not delete or overwrite existing state to retry the seed.

~~~sh
# First installation only, service inactive and no existing state.
set -eu
python3 -IB ./seed_registry.py
python3 -IB ./seed_registry.py --apply
~~~

Check the mapping after seeding. Enable the service for normal boot only when
requested. If the running ADSP has retained its previous state, a service
restart may not refresh the sensor list. Save work and obtain approval before
a normal reboot, then repeat the checks in the new session.

~~~sh
set -eu
/usr/lib/tb522fu-ssc/hexagonrpcd --check
systemctl enable --now tb522fu-hexagonrpcd.service
journalctl -b -u tb522fu-ssc-prepare -u tb522fu-hexagonrpcd -n 50
ssccli --sensor=accelerometer --timeout=3
ssccli --sensor=light --timeout=3
~~~

For optional gaze support, verify the matching AON module and service order,
then install the local `tb522fu-aon-og0ve` package. It provides the read-only
`vendor/lib64/camera/og0ve_4.pb` file under the same TB522FU root. A missing
file error during INIT is useful evidence. Status 1 alone is inconclusive.
Keep the camera data read-only and test gaze only in an authorized session.

The preparation unit explicitly requests fastrpc without changing the module
blacklist. The service uses only /dev/fastrpc-adsp-secure. It runs a mapping
check before attaching. Check for real measurements and the corresponding
SensorProxy properties before enabling any dependent automation. A successful
mapping check alone cannot establish hardware readiness.

For additional diagnostics install the optional tb522fu-ssc-trace package
using pacman -U, reload systemd and restart tb522fu-hexagonrpcd. Its drop-in
replaces only ExecStart. To return to the standard daemon remove the trace
package with pacman -R, reload systemd and restart the service.

To roll back stop dependent consumers, disable and stop tb522fu-hexagonrpcd,
remove the trace package if present and use pacman -R tb522fu-ssc-socinfo
tb522fu-hexagonrpcd in a single transaction. Reload systemd and retain the
device-local state for recovery. No kernel or partition changes are required.
