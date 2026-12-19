import contextlib
import os
from pathlib import Path
import shlex
import tempfile
from unittest.mock import patch

RETIRED_CLIENTS = ('claude', 'codex')


@contextlib.contextmanager
def retired_client_traps():
    """Shadow the retired CLIs on PATH: each records its argv, then fails.

    Yields a callable returning the recorded calls. Caught errors still leave a record.
    """
    with tempfile.TemporaryDirectory(prefix='retired clients ') as directory:
        base = Path(directory).resolve()
        bin_dir = base / 'bin'
        bin_dir.mkdir()
        log = base / 'calls.log'
        for name in RETIRED_CLIENTS:
            trap = bin_dir / name
            trap.write_text(f'#!/bin/sh\nprintf \'%s\\n\' "{name} $*" >> {shlex.quote(str(log))}\nexit 97\n')
            trap.chmod(0o755)
        # Sentinels: a retired home override must never be read or written.
        sentinels = {'CLAUDE_CONFIG_DIR': str(base / 'sentinel-claude'), 'CODEX_HOME': str(base / 'sentinel-codex')}
        path = f'{bin_dir}{os.pathsep}{os.environ["PATH"]}'
        with patch.dict(os.environ, {'PATH': path, **sentinels}):
            yield lambda: log.read_text().splitlines() if log.exists() else []
