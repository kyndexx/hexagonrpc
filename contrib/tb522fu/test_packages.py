# SPDX-License-Identifier: GPL-3.0-or-later
"""Host-only acceptance checks for the generated package set."""
import argparse
import gzip
from pathlib import Path
import tarfile
import unittest

from build import BIN, HASHES, NAME, QCOM, UNIT, VERSION, sha


class Packages(unittest.TestCase):
    def unpack(self, name, version=VERSION, arch="aarch64"):
        path = output / f"{name}-{version}-{arch}.pkg.tar.gz"
        data = {}
        with tarfile.open(path) as tar:
            seen = set()
            for member in tar:
                key = member.name
                self.assertNotIn(key, seen)
                seen.add(key)
                self.assertTrue(key in (".PKGINFO", ".MTREE", "usr") or key.startswith("usr/"))
                self.assertNotIn("..", key.split("/"))
                self.assertEqual((member.uid, member.gid), (0, 0))
                if member.isdir():
                    self.assertEqual(member.mode, 0o755)
                    continue
                self.assertTrue(member.isfile())
                self.assertEqual(member.mode, 0o755 if key.startswith(BIN) else 0o644)
                data[key] = tar.extractfile(member).read()
        manifest = gzip.decompress(data.pop(".MTREE")).decode().splitlines()
        for key, value in data.items():
            line, = [x for x in manifest if x.startswith("./" + key + " ")]
            self.assertIn("sha256digest=" + sha(value), line)
        info = data.pop(".PKGINFO").decode().splitlines()
        self.assertIn("pkgname = " + name, info)
        self.assertIn("arch = " + arch, info)
        self.assertIn("pkgver = " + version, info)
        return data

    def test_daemon(self):
        data = self.unpack(NAME)
        unit = data.pop(UNIT + NAME + ".service")
        prepare = data.pop(UNIT + "tb522fu-ssc-prepare.service")
        self.assertIn(b"ExecStart=/usr/bin/modprobe fastrpc\n", prepare)
        for service in (prepare, unit):
            self.assertIn(b"ConditionArchitecture=arm64\n", service)
            self.assertIn(b"grep -Fxq lenovo-tb522fu /etc/tb522fu/board\n", service)
        for line in (b"DevicePolicy=closed", b"DeviceAllow=/dev/fastrpc-adsp-secure rw",
                     b"ProtectSystem=strict", b"CapabilityBoundingSet=", b"StateDirectoryMode=0700",
                     b"ExecStartPre=/usr/lib/tb522fu-ssc/hexagonrpcd --check"):
            self.assertIn(line, unit.splitlines())
        self.assertEqual(sha(data.pop(BIN + "hexagonrpcd")), HASHES["hexagonrpcd"])
        self.assertEqual(set(data), {f"usr/share/doc/{NAME}/BUILD.txt",
                                     f"usr/share/licenses/{NAME}/COPYING"})

    def test_socinfo(self):
        data = self.unpack("tb522fu-ssc-socinfo", "1-1", "any")
        expected = {"soc_id": b"639\n", "hw_platform": b"QRD\n", "platform_subtype": b"QRD\n",
                    "platform_subtype_id": b"0\n", "platform_version": b"131072\n"}
        self.assertEqual(data, {QCOM + "socinfo/" + k: v for k, v in expected.items()})

    def test_trace(self):
        if not trace:
            self.skipTest("Pass --trace to check the optional diagnostic package")
        data = self.unpack("tb522fu-ssc-trace")
        self.assertEqual(sha(data.pop(BIN + "hexagonrpcd-trace")), HASHES["hexagonrpcd-trace"])
        dropin = data.pop(UNIT + NAME + ".service.d/50-trace.conf")
        daemon = self.unpack(NAME)[UNIT + NAME + ".service"]
        command, = [x for x in daemon.splitlines() if x.startswith(b"ExecStart=")]
        self.assertEqual(dropin, b"[Service]\nExecStart=\n" +
                         command.replace(b"/hexagonrpcd ", b"/hexagonrpcd-trace ") + b"\n")
        self.assertFalse(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    output, trace = args.out, args.trace
    unittest.main(argv=[__file__], verbosity=2)
