"""Install and remove only MoleculeFlow's pinned Lefthook launchers."""

import errno
import hashlib
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import uuid
from contextlib import ExitStack, contextmanager
from pathlib import Path

# Fingerprints cover the entire stock v2.2.2 launcher after normalizing LF
# and replacing the two occurrences of the verified executable path.
RELEASES = {
    "linux": (
        "4fbf89eb7748c6aed84d833ee1a29edac48fae614468ca9a82896ec32f2800b6",
        {
            "pre-commit": (
                "a71d22237b3e74fb42310400678b3f8182d9616622609922bcc796d357c94c5f"
            ),
            "pre-push": (
                "0573ab752842812b15bd8b30aa70981d8dd89276fb2c1b5090cacd7cfa1926e6"
            ),
        },
    ),
    "win32": (
        "d45842ed8c7c3d8931f779a6d7eb819cdd12251bdf9ff447352c975d6fcb5b7f",
        {
            "pre-commit": (
                "c0af04e28e683b2d27317f60889a33aa3626320ec18380141a3ff41aacc71170"
            ),
            "pre-push": (
                "61055feae3278354de8fb62cedfe4119d7ea978c7a0de7cc1360aa6f7857da42"
            ),
        },
    ),
}


def git_path(flag):
    output = subprocess.check_output(
        ["git", "rev-parse", "--path-format=absolute", *flag], encoding="utf-8"
    )
    return Path(output.rstrip("\n"))


def checked_launchers(binary, fingerprints):
    # Isolate template generation from repository and user Git configuration.
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("GIT_", "LEFTHOOK_"))
    }
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    with tempfile.TemporaryDirectory(prefix="moleculeflow-lefthook-") as tmp:
        root = Path(tmp)
        subprocess.run(
            ["git", "init", "-q", "--template="], cwd=root, env=env, check=True
        )
        (root / "lefthook.yml").write_text(
            "assert_lefthook_installed: true\nno_auto_install: true\n"
            "pre-commit: {}\npre-push: {}\n",
            encoding="utf-8",
            newline="\n",
        )
        subprocess.run(
            [str(binary), "install", *fingerprints],
            cwd=root,
            env=env,
            stdout=subprocess.DEVNULL,
            check=True,
        )
        launchers = {}
        binary_path = os.path.normcase(binary.as_posix())
        for name, fingerprint in fingerprints.items():
            launcher = (root / ".git/hooks" / name).read_text(encoding="utf-8")
            lines = []
            for line in launcher.splitlines():
                match = re.fullmatch(
                    r"  elif (.+) -h >/dev/null 2>&1", line
                ) or re.fullmatch(r'    (.+) "\$@"', line)
                if match:
                    rendered = [
                        os.path.normcase(part.replace("\\", "/"))
                        for part in shlex.split(match[1])
                    ]
                    if rendered == [binary_path]:
                        line = line.replace(match[1], "@VERIFIED_BINARY@")
                lines.append(line)
            normalized = "\n".join(lines) + "\n"
            footer = f'call_lefthook run "{name}" "$@"\n'
            if hashlib.sha256(
                normalized.encode()
            ).hexdigest() != fingerprint or not launcher.endswith(footer):
                raise ValueError(f"Unknown Lefthook 2.2.2 launcher template for {name}")
            flags = " --force --no-stage-fixed" if name == "pre-commit" else " --force"
            launchers[name] = (
                launcher.removesuffix(footer).replace(
                    "#!/bin/sh\n",
                    "#!/bin/sh\n"
                    "if [ ! -f lefthook.yml ] || [ -L lefthook.yml ]; then\n"
                    "  printf '%s\\n' 'Missing lefthook.yml or invalid config path. "
                    "Switch back or uninstall from a tooling checkout.' >&2\n"
                    "  exit 1\n"
                    "fi\n"
                    "export LEFTHOOK_CONFIG=lefthook.yml\n",
                    1,
                )
                + "export GIT_OPTIONAL_LOCKS=0 GIT_NO_REPLACE_OBJECTS=1\n"
                + f"LEFTHOOK_BIN={shlex.quote(binary.as_posix())}\n"
                + f'call_lefthook run{flags} "{name}" "$@"\n'
            ).encode()
    return launchers


@contextmanager
def pin_windows_directory(path):
    # Opening the reparse point itself prevents implicit traversal. Holding the
    # handle without delete sharing prevents directory replacement or renaming.
    from ctypes import WinDLL, WinError, byref, c_int, c_void_p, get_last_error, sizeof
    from ctypes.wintypes import BOOL, DWORD, HANDLE, LPCWSTR

    kernel = WinDLL("kernel32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = [LPCWSTR, DWORD, DWORD, c_void_p, DWORD, DWORD, HANDLE]
    open_file.restype = HANDLE
    close = kernel.CloseHandle
    close.argtypes = [HANDLE]
    close.restype = BOOL
    attributes = kernel.GetFileInformationByHandleEx
    attributes.argtypes = [HANDLE, c_int, c_void_p, DWORD]
    attributes.restype = BOOL

    list_directory_and_attributes, share_read_write, open_existing = 0x81, 0x3, 3
    backup_semantics, open_reparse_point = 0x02000000, 0x00200000
    handle = open_file(
        str(path),
        list_directory_and_attributes,
        share_read_write,
        None,
        open_existing,
        backup_semantics | open_reparse_point,
        None,
    )
    if handle == c_void_p(-1).value:
        raise WinError(get_last_error())
    try:
        info = (DWORD * 2)()
        file_attribute_tag_info = 9
        if not attributes(handle, file_attribute_tag_info, byref(info), sizeof(info)):
            raise WinError(get_last_error())
        if (
            not info[0] & stat.FILE_ATTRIBUTE_DIRECTORY
            or info[0] & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(f"Redirected hooks directory component refused: {path}")
        yield
    finally:
        close(handle)


@contextmanager
def pin_hooks(path, create):
    parent_fd = None
    with ExitStack() as stack:
        for directory in [*reversed(path.parents), path]:
            name = directory.name if parent_fd is not None else directory
            if directory == path and create:
                try:
                    os.mkdir(name, dir_fd=parent_fd)
                except FileExistsError:
                    pass
            try:
                if os.name == "nt":
                    stack.enter_context(pin_windows_directory(directory))
                else:
                    parent_fd = os.open(
                        name,
                        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                        dir_fd=parent_fd,
                    )
                    stack.callback(os.close, parent_fd)
            except FileNotFoundError:
                if directory == path and not create:
                    yield None
                    return
                raise
            except OSError as error:
                if error.errno in (errno.ENOTDIR, errno.ELOOP):
                    raise ValueError(
                        f"Redirected hooks directory component refused: {directory}"
                    ) from error
                raise
        yield Hooks(path, parent_fd)


class Hooks:
    def __init__(self, path, fd):
        self.path = path
        self.fd = fd
        self.identity = os.fstat(fd) if fd is not None else path.lstat()

    def entry(self, name):
        return name if self.fd is not None else self.path / name

    def info(self, name):
        return os.stat(self.entry(name), dir_fd=self.fd, follow_symlinks=False)

    def ensure_attached(self):
        try:
            current = self.path.lstat()
        except FileNotFoundError:
            current = None
        if (
            current is None
            or not stat.S_ISDIR(current.st_mode)
            or getattr(current, "st_file_attributes", 0)
            & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not os.path.samestat(current, self.identity)
        ):
            raise ValueError("Hooks directory moved or redirected during setup")

    def owned(self, name, expected):
        if self.fd is None:
            self.ensure_attached()
        try:
            info = self.info(name)
        except FileNotFoundError:
            return None
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or getattr(info, "st_file_attributes", 0)
            & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(
                f"Unrecognized existing hook {name}: link or non-regular entry"
            )
        if os.name != "nt" and not os.access(
            self.entry(name), os.X_OK, dir_fd=self.fd, follow_symlinks=False
        ):
            raise ValueError(
                f"Unrecognized existing hook {name}: file is not executable"
            )
        with os.fdopen(
            os.open(
                self.entry(name),
                os.O_RDONLY
                | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_BINARY", 0)
                | getattr(os, "O_NONBLOCK", 0),
                dir_fd=self.fd,
            ),
            "rb",
        ) as stream:
            opened = os.fstat(stream.fileno())
            if not os.path.samestat(info, opened) or opened.st_nlink != 1:
                raise ValueError(f"Existing hook {name} changed during inspection")
            if stream.read(len(expected) + 1) != expected:
                raise ValueError(
                    f"Unrecognized existing hook {name}: launcher content differs"
                )
        return info

    def unlink(self, name):
        if self.fd is None:
            self.ensure_attached()
        os.unlink(self.entry(name), dir_fd=self.fd)

    def remove_owned(self, name, expected, original):
        self.ensure_attached()
        current = self.owned(name, expected)
        if current is None or not os.path.samestat(original, current):
            raise ValueError(f"Existing hook {name} changed before removal")
        self.unlink(name)

    def publish(self, name, data, installed):
        temporary = f".moleculeflow-{uuid.uuid4().hex}"
        self.ensure_attached()
        fd = os.open(
            self.entry(temporary),
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
            0o755,
            dir_fd=self.fd,
        )
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                if os.name != "nt":
                    os.fchmod(stream.fileno(), 0o755)
                identity = os.fstat(stream.fileno())
            self.ensure_attached()
            os.link(
                self.entry(temporary),
                self.entry(name),
                src_dir_fd=self.fd,
                dst_dir_fd=self.fd,
                follow_symlinks=False,
            )
            installed[name] = identity
        finally:
            self.unlink(temporary)

    def remaining(self, launchers):
        states = []
        for name, data in launchers.items():
            try:
                status = "owned" if self.owned(name, data) is not None else "absent"
            except ValueError:
                status = "unrecognized"
            except OSError:
                status = "unverified"
            states.append(f"{name}={status}")
        return ", ".join(states)


def update_hooks(path, launchers, action):
    with pin_hooks(path, create=action == "install") as hooks:
        if hooks is None:
            return
        hooks.ensure_attached()
        lock = "moleculeflow-phase1.lock"
        os.mkdir(hooks.entry(lock), dir_fd=hooks.fd)
        errors = []
        installed = {}
        try:
            present = {
                name: hooks.owned(name, data) for name, data in launchers.items()
            }
            try:
                for name, original in present.items():
                    if action == "uninstall" and original is not None:
                        hooks.remove_owned(name, launchers[name], original)
                    elif action == "install" and original is None:
                        hooks.publish(name, launchers[name], installed)
                hooks.ensure_attached()
            except (OSError, ValueError) as error:
                errors.append(str(error))
                for name, identity in installed.items():
                    try:
                        # On POSIX rollback can safely use the pinned original
                        # even if its former name now points somewhere else.
                        current = hooks.owned(name, launchers[name])
                        if current is None or not os.path.samestat(identity, current):
                            raise ValueError(
                                f"Published hook {name} changed before rollback"
                            )
                        hooks.unlink(name)
                    except (OSError, ValueError) as rollback_error:
                        errors.append(f"Rollback of {name}: {rollback_error}")
        finally:
            try:
                if hooks.fd is None:
                    hooks.ensure_attached()
                os.rmdir(hooks.entry(lock), dir_fd=hooks.fd)
            except (OSError, ValueError) as error:
                errors.append(f"Setup lock cleanup: {error}")
        if errors:
            message = " | ".join(errors)
            raise OSError(f"{message}. Remaining hooks: {hooks.remaining(launchers)}")


def main():
    try:
        action, supplied = sys.argv[1:]
        if action not in ("install", "uninstall") or sys.platform not in RELEASES:
            raise ValueError(
                "Use install or uninstall on native Linux or Windows Git Bash"
            )
        # Git's absolute path output can already have followed a link. Derive
        # the names from the actual working directory before opening any of them.
        checkout = Path.cwd().parent
        git_dir = checkout / ".git"
        hooks = git_dir / "hooks"
        config = subprocess.run(
            ["git", "config", "--get", "core.hooksPath"], capture_output=True
        )
        if config.returncode != 1:
            raise ValueError(
                "Custom core.hooksPath refused. Existing Git configuration preserved."
            )
        if (
            git_path(["--show-toplevel"]) != checkout
            or git_path(["--git-dir"]) != git_dir
            or git_path(["--git-common-dir"]) != git_dir
            or git_path(["--git-path", "hooks"]) != hooks
        ):
            raise ValueError(
                "Standalone .git/hooks required. Redirected paths refused."
            )

        binary = Path(supplied).resolve(strict=True)
        checksum, fingerprints = RELEASES[sys.platform]
        with binary.open("rb") as executable:
            if hashlib.file_digest(executable, "sha256").hexdigest() != checksum:
                raise ValueError(
                    "Lefthook binary does not match the approved 2.2.2 artifact"
                )
        update_hooks(hooks, checked_launchers(binary, fingerprints), action)
        print(
            f"MoleculeFlow Lefthook {action} complete. Unrelated hooks were preserved."
        )
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"MoleculeFlow hook setup: {error}") from error


if __name__ == "__main__":
    main()
