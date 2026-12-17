"""Build a local copy of the BLAST python-crush extension and placement driver."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import tarfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def unpack(dest):
    expected = {}
    for line in (HERE / "sources.sha256").read_text().splitlines():
        digest, path = line.split("  ")
        expected[path] = digest
    with tarfile.open(HERE / "python-crush-src.tar.xz") as archive:
        for entry in archive:
            path = Path(entry.name)
            if (not entry.isfile() or path.is_absolute() or ".." in path.parts
                    or entry.name not in expected):
                raise ValueError(f"unexpected archive member {path}")
            data = archive.extractfile(entry).read()
            if hashlib.sha256(data).hexdigest() != expected.pop(entry.name):
                raise ValueError(f"source checksum mismatch for {path}")
            target = dest / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    if expected:
        raise ValueError(f"missing archive members {sorted(expected)}")


def build(out, log):
    def checked(cmd, cwd=out):
        print(*cmd, file=log, flush=True)
        subprocess.run(cmd, cwd=cwd, check=True, stdout=log, stderr=subprocess.STDOUT)

    src = out / "source"
    unpack(src)
    lib = src / "crush/libcrush"
    # Wrapper-only fixes in the extracted copy. The fork disabled choose_args
    # allocation and switched results from borrowed item names to new Python ints.
    wrapper = lib / "libcrush.cc"
    text = wrapper.read_text()
    text = text.replace("  int allocated;", "  int allocated = 0;")
    text = text.replace("    Py_INCREF(python_result); // because SetItem steals a reference",
                        "    if (python_result == Py_None) Py_INCREF(python_result);")
    wrapper.write_text("// BLAST AE, 2026-12-15: fix cleanup flag and PyLong ownership.\n" + text)
    obj = out / "obj"
    checked(["cmake", "-S", lib, "-B", obj, "-DCMAKE_POLICY_VERSION_MINIMUM=3.5"])
    # setup.cfg lists the original fork's translation units. NO_ATOMIC_OPS
    # selects Ceph's existing spinlocks for reference counts on this serial path.
    units = sorted(p for p in lib.rglob("*") if p.suffix in {".c", ".cc", ".cpp"})
    objects = []
    for unit in units:
        compiler = ["gcc"] if unit.suffix == ".c" else ["g++", "-std=c++11"]
        output = obj / (unit.name + ".o")
        checked(compiler + ["-fPIC", "-O1", "-pthread", "-D__STANDALONE_CRUSH__",
                             "-DNO_ATOMIC_OPS", "-I.", "-Icrush", "-I", obj,
                             "-I", sysconfig.get_path("include"), "-c", unit, "-o", output], lib)
        objects.append(output)
    package = out / "crush"
    package.mkdir()
    shutil.copyfile(src / "crush/__init__.py", package / "__init__.py")
    ext = package / ("libcrush" + sysconfig.get_config_var("EXT_SUFFIX"))
    checked(["g++", "-shared", "-pthread", *objects, "-o", ext])
    checked([sys.executable, "-B", "-S", "-c",
             "from crush import Crush,LibCrush; assert len(LibCrush().ceph_pool_pps(3, 16, 16)) == 16"])
    # Compile the public-domain Jenkins function from the fork without pulling in
    # the rest of Ceph's headers. The driver only uses a power-of-two PG mask.
    source = (ROOT / "src/common/ceph_hash.cc").read_text()
    block = source[source.index("/*"):source.index("unsigned ceph_str_hash_linux")]
    (obj / "rjenkins.h").write_text(block + "\n#undef mix\n")
    checked(["g++", "-std=c++17", "-O2", "-I", ROOT / "src", "-I", obj,
             HERE / "placement.cc", "-o", out / "placement"])
    checked(["g++", "-std=c++17", "-O2", "-I", ROOT / "src", "-I", obj,
             HERE / "placement_ext.cc", "-o", out / "placement_ext"])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True, help="a new directory")
    args = cli.parse_args()
    out = args.out.resolve()
    if out.exists():
        cli.error("choose a new --out directory to preserve previous builds")
    for tool in ("cmake", "gcc", "g++"):
        if not shutil.which(tool):
            cli.error(f"missing build tool {tool}")
    if not (Path(sysconfig.get_path("include")) / "Python.h").is_file():
        cli.error("install development headers for the selected Python")
    out.mkdir(parents=True)
    log_file = out / "build.log"
    print(f"Building from checked sources. Compiler output in {log_file}", flush=True)
    try:
        with log_file.open("x") as log:
            build(out, log)
    except subprocess.CalledProcessError:
        print(log_file.read_text()[-1800:], file=sys.stderr)
        raise
    print(f"Built {out / 'crush'} and {out / 'placement'}")


if __name__ == "__main__":
    main()
