# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the isolated TB522FU variant from the pinned upstream Git tree."""
import argparse
import gzip
import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import subprocess
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = "3702396f3ef64a9e56af3aabc4d926f7007dd7ea"
NAME = "tb522fu-hexagonrpcd"
VERSION = "0.5.0.r3702396-1"
QCOM = "usr/share/qcom/sm8750/Lenovo/TB522FU/"
UNIT = "usr/lib/systemd/system/"
BIN = "usr/lib/tb522fu-ssc/"
HASHES = {
    "hexagonrpcd": "5512f47a32a511034586afe678df2ccc824cdfceb66e60aeabc0e0db7e141b50",
    "hexagonrpcd-trace": "fa46e3cf22e044c2adc26fa38c6798af9535f948436be1940c51df66844e7f20",
}
SOC = {"soc_id": "639", "hw_platform": "QRD", "platform_subtype": "QRD",
       "platform_subtype_id": "0", "platform_version": "131072"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def prepare(work, trace=False):
    # Ignore all untracked/modified host files. Only extract selected regular files.
    archive = subprocess.check_output([
        "git", "-c", "core.autocrlf=false", "archive", BASE,
        "include", "libhexagonrpc", "hexagonrpcd", "COPYING",
    ], cwd=ROOT)
    src = work / ("trace" if trace else "src")
    src.mkdir()
    with tarfile.open(fileobj=io.BytesIO(archive)) as tree:
        for member in tree:
            if not member.isfile():
                continue
            dest = (src / member.name).resolve()
            dest.relative_to(src.resolve())
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(tree.extractfile(member).read())
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(work.resolve()))
    for patch in ["ssc.patch"] + (["trace.patch"] if trace else []):
        for options in (["--check"], []):
            subprocess.run(["git", "-c", "core.autocrlf=false", "apply",
                            *options, str(HERE / patch)], cwd=src, env=env, check=True)
    return src


def compile_daemon(work, zig, trace=False):
    src = prepare(work, trace)
    exe = "hexagonrpcd-trace" if trace else "hexagonrpcd"
    files = [str(p.relative_to(work)) for d in ("libhexagonrpc", "hexagonrpcd")
             for p in sorted((src / d).rglob("*.c"))]
    flags = [
        "-target", "aarch64-linux-gnu.2.34", "-std=gnu11", "-D_GNU_SOURCE",
        "-O2", "-Wall", "-Wextra", "-Wno-unused-parameter", "-Werror=format-security",
        "-fPIE", "-pie", "-fstack-protector-strong", "-D_FORTIFY_SOURCE=2",
        "-Wl,-z,relro,-z,now", "-s", f"-I{src.name}/include",
    ]
    subprocess.run([zig, "cc", *flags, *files, "-o", exe], cwd=work, check=True)
    binary = (work / exe).read_bytes()
    print(exe, sha(binary))
    if sha(binary) != HASHES[exe]:
        raise ValueError("Binary differs from the reviewed Zig 0.14.1 build")
    return binary


def package(out, epoch, name, version, arch, deps, files):
    """Build an unsigned pacman package with fixed uid/gid, modes and timestamps."""
    entries = dict(files)
    for path in files:
        if not path.startswith("usr/") or ".." in path.split("/"):
            raise ValueError(path)
        for directory in PurePosixPath(path).parents:
            if str(directory) != ".":
                entries[str(directory) + "/"] = (0o755, None)
    size = sum(len(data or b"") for _, data in entries.values())
    info = [
        f"pkgname = {name}", f"pkgbase = {name}", f"pkgver = {version}",
        f"pkgdesc = Lenovo TB522FU SSC integration ({name})",
        "url = https://github.com/linux-msm/hexagonrpc", f"builddate = {epoch}",
        "packager = TB522FU Local Build", f"size = {size}", f"arch = {arch}",
        "license = GPL-3.0-or-later", *["depend = " + dep for dep in deps],
    ]
    items = [(".PKGINFO", (0o644, ("\n".join(info) + "\n").encode())), *sorted(entries.items())]
    mtree = ["#mtree"]
    for path, (mode, data) in items:
        attrs = "type=dir" if data is None else f"type=file size={len(data)} sha256digest={sha(data)}"
        mtree.append(f"./{path.rstrip('/')} time={epoch}.0 mode={mode:o} uid=0 gid=0 {attrs}")
    manifest = gzip.compress(("\n".join(mtree) + "\n").encode(), mtime=0)
    items.insert(1, (".MTREE", (0o644, manifest)))
    buf = io.BytesIO()
    with tarfile.open(mode="w", fileobj=buf, format=tarfile.GNU_FORMAT) as tar:
        for path, (mode, data) in items:
            entry = tarfile.TarInfo(path)
            entry.uname = entry.gname = "root"
            entry.mode, entry.mtime = mode, epoch
            entry.type = tarfile.DIRTYPE if data is None else tarfile.REGTYPE
            entry.size = len(data or b"")
            tar.addfile(entry, None if data is None else io.BytesIO(data))
    payload = gzip.compress(buf.getvalue(), mtime=0)
    dest = out / f"{name}-{version}-{arch}.pkg.tar.gz"
    dest.write_bytes(payload)
    print(dest.name, sha(payload))


def build(out, zig, epoch, trace):
    out.mkdir(exist_ok=True, parents=True)
    if subprocess.check_output([zig, "version"], text=True).strip() != "0.14.1":
        raise ValueError("Expected Zig 0.14.1")
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        work = Path(tmp)
        daemon = compile_daemon(work, zig)
        if trace:
            debug = compile_daemon(work, zig, True)
        files = {
            BIN + "hexagonrpcd": (0o755, daemon),
            f"usr/share/licenses/{NAME}/COPYING": (0o644, (work / "src/COPYING").read_bytes()),
        }
        for unit in [NAME + ".service", "tb522fu-ssc-prepare.service"]:
            files[UNIT + unit] = (0o644, (HERE / unit).read_text(encoding="utf8").encode())
        for directory in ["socinfo/", "dsp/adsp/", "vendor/lib64/camera/"]:
            files[QCOM + directory] = (0o755, None)
        evidence = f"linux-msm/hexagonrpc {BASE}\nKIDult2226/y900-porting dc620cf\nZig 0.14.1\n"
        evidence += f"{sha((HERE / 'ssc.patch').read_bytes())}  ssc.patch\n{sha(daemon)}  hexagonrpcd\n"
        files[f"usr/share/doc/{NAME}/BUILD.txt"] = (0o644, evidence.encode())
        package(out, epoch, NAME, VERSION, "aarch64",
                ["glibc>=2.34", "systemd", "coreutils", "grep", "kmod"], files)
        package(out, epoch, "tb522fu-ssc-socinfo", "1-1", "any", [NAME, "tb522fu-sensors"],
                {QCOM + "socinfo/" + k: (0o644, (v + "\n").encode()) for k, v in SOC.items()})
        if trace:
            lines = files[UNIT + NAME + ".service"][1].decode().splitlines()
            start, = [line for line in lines if line.startswith("ExecStart=")]
            dropin = "[Service]\nExecStart=\n" + start.replace("/hexagonrpcd ", "/hexagonrpcd-trace ") + "\n"
            package(out, epoch, "tb522fu-ssc-trace", VERSION, "aarch64", [NAME + "=" + VERSION], {
                BIN + "hexagonrpcd-trace": (0o755, debug),
                UNIT + NAME + ".service.d/50-trace.conf": (0o644, dropin.encode()),
            })


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zig", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    output = args.out.resolve()
    if output.is_relative_to(ROOT):
        parser.error("Choose an output directory outside the source tree")
    epoch = os.environ.get("SOURCE_DATE_EPOCH") or subprocess.check_output(
        ["git", "show", "-s", "--format=%ct", "HEAD"], cwd=ROOT, text=True)
    build(output, args.zig.resolve(), int(epoch), args.trace)
