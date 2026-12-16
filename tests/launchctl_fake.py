"""In-memory stand-in for the launchctl subcommands used by scripts/launchd-job.py."""
import plistlib
from types import SimpleNamespace


class FakeLaunchctl:
    def __init__(self):
        self.loaded = {}
        self.calls = []
        self.failing_bootstraps = 0

    def __call__(self, args, **kwargs):
        self.calls.append(list(args))
        verb = args[1]
        if verb == 'print':
            label = args[2].rsplit('/', 1)[-1]
            if label not in self.loaded:
                return SimpleNamespace(returncode=113, stdout='', stderr='Could not find service')
            path = self.loaded[label]
            stdout = (f'gui/501/{label} = {{\n\tactive count = 0\n\tpath = {path}\n'
                      f'\tstdout path = /tmp/out.log\n\tstderr path = /tmp/err.log\n}}\n')
            return SimpleNamespace(returncode=0, stdout=stdout, stderr='')
        if verb == 'bootout':
            self.loaded.pop(args[2].rsplit('/', 1)[-1], None)
            return SimpleNamespace(returncode=0, stdout='', stderr='')
        if verb == 'bootstrap':
            if self.failing_bootstraps:
                self.failing_bootstraps -= 1
                return SimpleNamespace(returncode=1, stdout='', stderr='failure')
            with open(args[3], 'rb') as stream:
                self.loaded[plistlib.load(stream)['Label']] = args[3]
            return SimpleNamespace(returncode=0, stdout='', stderr='')
        raise AssertionError(f'unexpected launchctl call: {args}')

    def commands(self, verb):
        return [call for call in self.calls if call[1] == verb]
