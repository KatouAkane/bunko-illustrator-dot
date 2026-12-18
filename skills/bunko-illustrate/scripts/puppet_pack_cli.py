"""Compile a v1 puppet under trusted physical directories.

Linux pins directories; Windows requires trusted stable local fixed-drive paths.
Atomic no-overwrite publication requires filesystem support and trusted directories.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
import ctypes
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys

from bunko_core.puppet_pack import MAX_PNG, ROLES, compile_assets, validate_manifest

_LINUX = sys.platform == "linux"
_WINDOWS = os.name == "nt"
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
_DEVICE = re.compile(r"(?i:con|prn|aux|nul|com[0-9]|lpt[0-9])")
_SIMPLE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
_MANIFEST = "character_puppet_pack.json"


def _physical(info, kind):
    correct = stat.S_ISDIR if kind == "directory" else stat.S_ISREG
    if not correct(info.st_mode) or not info.st_ino or getattr(info, "st_file_attributes", 0) & _REPARSE:
        raise ValueError(f"Expected physical {kind}; links and unknown identities are not allowed")
    return info


def _absolute(path):
    if ".." in path.parts or (path.drive and not path.is_absolute()):
        raise ValueError("Use an unambiguous local path without parent traversal")
    return path.absolute()


def _same(expected, found):
    if expected is None or not os.path.samestat(expected, found):
        raise ValueError("File or directory identity changed")


@dataclass
class _Directory:
    path: Path
    fd: int | None
    identity: os.stat_result
    parent: _Directory | None = None

    def check(self):
        if self.fd is None:
            cur = self
            while cur is not None:
                _same(cur.identity, _physical(cur.path.lstat(), "directory"))
                cur = cur.parent

    def target(self, name):
        return self.path / name if self.fd is None else name

    def stat(self, name):
        return os.stat(self.target(name), dir_fd=self.fd, follow_symlinks=False)

    def require_exact(self, name):
        if name not in os.listdir(self.path if self.fd is None else self.fd):
            raise ValueError("Path spelling must exactly match a directory entry")

    @contextmanager
    def child(self, name):
        self.check()
        self.require_exact(name)
        identity = _physical(self.stat(name), "directory")
        fd = (os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=self.fd)
              if self.fd is not None else None)
        try:
            if fd is not None:
                _same(identity, _physical(os.fstat(fd), "directory"))
            yield _Directory(self.path / name, fd, identity, self)
        finally:
            if fd is not None:
                os.close(fd)

    def mkdir(self, name):
        os.mkdir(self.target(name), mode=0o700, dir_fd=self.fd)


@contextmanager
def _directory(path):
    path = _absolute(path)
    if not (_LINUX or _WINDOWS):
        raise ValueError("Safe puppet publication is supported on Linux and trusted Windows local drives")
    if _WINDOWS:
        if not re.fullmatch(r"[A-Za-z]:", path.drive):
            raise ValueError("Use a Windows local drive, not a network or device namespace")
        drive_type = ctypes.WinDLL("kernel32", use_last_error=True, winmode=0x800).GetDriveTypeW
        drive_type.argtypes, drive_type.restype = (ctypes.c_wchar_p,), ctypes.c_uint
        if drive_type(path.anchor) != 3:  # DRIVE_FIXED
            raise ValueError("Use a trusted Windows local fixed drive")
    elif path.anchor != "/" or not shutil.rmtree.avoids_symlink_attacks:
        raise ValueError("This filesystem path lacks the required directory-handle protections")
    anchor = Path(path.anchor)
    identity = _physical(anchor.lstat(), "directory")
    with ExitStack() as stack:
        fd = os.open(anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW) if _LINUX else None
        if fd is not None:
            stack.callback(os.close, fd)
            _same(identity, _physical(os.fstat(fd), "directory"))
        directory = _Directory(anchor, fd, identity)
        for part in path.parts[1:]:
            directory = stack.enter_context(directory.child(part))
        if _LINUX and (directory.identity.st_uid != os.geteuid() or directory.identity.st_mode & 0o022):
            raise ValueError("Use a directory owned by the current user and not group/other writable")
        yield directory


def _snapshot(directory, relative, limit):
    parts = relative.split("/")
    with ExitStack() as stack:
        for part in parts[:-1]:
            directory = stack.enter_context(directory.child(part))
        directory.check()
        name = parts[-1]
        directory.require_exact(name)
        before = _physical(directory.stat(name), "file")
        if not 0 < before.st_size <= limit:
            raise ValueError("Invalid input file size")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
        if _LINUX:
            flags |= os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(directory.target(name), flags, dir_fd=directory.fd), "rb") as fh:
            _same(before, _physical(os.fstat(fh.fileno()), "file"))
            data = fh.read(limit + 1)
            after = _physical(os.fstat(fh.fileno()), "file")
            directory.check()
            current = _physical(directory.stat(name), "file")
        _same(after, current)
        versions = {(info.st_size, info.st_mtime_ns, getattr(info, "st_birthtime_ns", 0) if _WINDOWS else info.st_ctime_ns) for info in (before, after, current)}
        if len(data) != before.st_size or len(versions) != 1:
            raise ValueError("Input file changed during capture")
        return data


def _json(raw):
    def unique(pairs):
        value = {}
        for k, v in pairs:
            if k in value:
                raise ValueError(f"Duplicate JSON key: {k}")
            value[k] = v
        return value

    return json.loads(raw, object_pairs_hook=unique)


def _write_new(directory, relative, payload):
    parts = relative.split("/")
    with ExitStack() as stack:
        for part in parts[:-1]:
            directory.check()
            try:
                directory.mkdir(part)
            except FileExistsError:
                pass  # Reuse only a physical directory inside our own stage.
            directory = stack.enter_context(directory.child(part))
        directory.check()
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        if _LINUX:
            flags |= os.O_NOFOLLOW
        with os.fdopen(os.open(directory.target(parts[-1]), flags, 0o600, dir_fd=directory.fd), "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())


def _rename_new(parent, stage, final):
    parent.check()
    if parent.fd is None:
        os.rename(parent.path / stage, parent.path / final)
        return
    rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if rename is None:
        raise ValueError("This Linux runtime does not provide atomic no-replace publication")
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(parent.fd, os.fsencode(stage), parent.fd, os.fsencode(final), 1) != 0:  # RENAME_NOREPLACE
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), final)


def _publish(parent, final, rendered, manifest):
    if not _SIMPLE.fullmatch(final) or final.endswith(".") or _DEVICE.fullmatch(final.split(".")[0]):
        raise ValueError("Use a simple new output directory name")
    parent.check()
    try:
        parent.stat(final)
    except FileNotFoundError:
        pass
    else:
        raise FileExistsError("Output directory already exists; nothing was replaced")
    stage = ".puppet-" + secrets.token_hex(12)
    parent.mkdir(stage)  # Exclusive; never clean up a directory we didn't create.
    identity = None
    try:
        identity = _physical(parent.stat(stage), "directory")
        with parent.child(stage) as work:
            _same(identity, work.identity)
            for name, payload in rendered.items():
                _write_new(work, name, payload)
            _write_new(work, _MANIFEST, manifest)
        _same(identity, _physical(parent.stat(stage), "directory"))
        _rename_new(parent, stage, final)
    except BaseException as primary:
        try:  # Leave a stage untouched if it is no longer the directory we created.
            parent.check()
            _same(identity, _physical(parent.stat(stage), "directory"))
            shutil.rmtree(parent.target(stage), dir_fd=parent.fd)
        except (OSError, ValueError):
            primary.add_note(f"Could not confirm cleanup of the private scratch directory {stage}")
        raise


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    for option in ("--manifest", "--asset-root", "--out-dir"):
        p.add_argument(option, required=True, type=Path)
    a = p.parse_args(argv)
    try:
        selected = _absolute(a.manifest)
        with _directory(selected.parent) as directory:
            doc = validate_manifest(_json(_snapshot(directory, selected.name, 16_384)))
        paths = [doc["body_base_rgba"], *(v for key in ROLES for v in doc[key].values())]
        with _directory(a.asset_root) as root:
            rendered = compile_assets(doc, {path: _snapshot(root, path, MAX_PNG) for path in paths})
        manifest = (json.dumps(doc, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")
        output = _absolute(a.out_dir)
        with _directory(output.parent) as parent:
            _publish(parent, output.name, rendered, manifest)
    except (ValueError, OSError) as exc:
        print(exc, *getattr(exc, "__notes__", []), sep="\n", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
