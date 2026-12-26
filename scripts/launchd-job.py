"""Install and remove macOS launchd jobs owned by agent-config."""
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile
from typing import Any


def environment(path: str) -> dict[str, str]:
    variables = {'PATH': path}
    for key in ('HOME', 'GH_CONFIG_DIR'):
        if os.environ.get(key):
            variables[key] = os.environ[key]
    return variables


def loaded_path(label: str) -> Path | None:
    # launchd identifies a job by its label only, so the file it was loaded from is the sole proof of ownership.
    result = subprocess.run(['launchctl', 'print', f'gui/{os.getuid()}/{label}'], capture_output=True, text=True, check=False)
    if result.returncode:
        return None
    for line in result.stdout.splitlines():
        match = re.fullmatch(r'\tpath = (.+)', line)
        if match:
            return Path(match.group(1))
    raise RuntimeError(f'Cannot read the loaded path of {label}')


def refuse_foreign_job(label: str, target: Path) -> bool:
    loaded = loaded_path(label)
    if loaded is not None and os.path.realpath(loaded) != os.path.realpath(target):
        raise ValueError(f'Refusing to touch {label}: loaded from {loaded}, not {target}')
    return loaded is not None


def install(config: dict[str, Any], agents: Path, marker: Path) -> Path:
    if sys.platform != 'darwin':
        raise ValueError('Automatic scheduling is supported on macOS only')
    label: str = config['Label']  # type: ignore[unreachable, unused-ignore]  # unreachable when mypy checks for Linux, as in CI
    target = agents / (label + '.plist')
    data = plistlib.dumps(config)
    if target.is_symlink() or marker.is_symlink():
        raise ValueError('Refusing symlinked scheduler files')
    if target.exists() and (not marker.exists() or target.read_bytes() != marker.read_bytes()):
        raise ValueError(f'Refusing to overwrite modified or unmanaged job: {target}')
    if marker.exists() and not target.exists():
        raise ValueError(f'Managed scheduler file is missing: {target}')
    loaded = refuse_foreign_job(label, target)
    marker.parent.mkdir(parents=True, exist_ok=True)
    agents.mkdir(parents=True, exist_ok=True)
    previous = target.read_bytes() if target.exists() else None
    previous_marker = marker.read_bytes() if marker.exists() else None
    domain = f'gui/{os.getuid()}'
    if loaded:
        subprocess.run(['launchctl', 'bootout', f'{domain}/{label}'], capture_output=True, check=False)
    fd, name = tempfile.mkstemp(prefix='.agent-config-', dir=agents)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
        try:
            os.replace(name, target)
            marker.write_bytes(data)
            result = subprocess.run(['launchctl', 'bootstrap', domain, str(target)], capture_output=True, text=True)
            if result.returncode:
                raise RuntimeError(f'Failed to start scheduler: {result.stderr.strip()}')
        except (OSError, RuntimeError):
            subprocess.run(['launchctl', 'bootout', f'{domain}/{label}'], capture_output=True, check=False)
            if previous is None:
                target.unlink(missing_ok=True)
            else:
                target.write_bytes(previous)
            if previous_marker is None:
                marker.unlink(missing_ok=True)
            else:
                marker.write_bytes(previous_marker)
            if previous is not None:
                subprocess.run(['launchctl', 'bootstrap', domain, str(target)], capture_output=True, check=False)
            raise
    finally:
        Path(name).unlink(missing_ok=True)
    return target


def uninstall(label: str, agents: Path, marker: Path) -> None:
    target = agents / (label + '.plist')
    if target.is_symlink() or marker.is_symlink():
        raise ValueError('Refusing symlinked scheduler files')
    if target.exists() and (not marker.exists() or target.read_bytes() != marker.read_bytes()):
        raise ValueError(f'Refusing to remove modified or unmanaged job: {target}')
    if refuse_foreign_job(label, target):
        subprocess.run(['launchctl', 'bootout', f'gui/{os.getuid()}/{label}'], capture_output=True, check=False)
    target.unlink(missing_ok=True)
    marker.unlink(missing_ok=True)
