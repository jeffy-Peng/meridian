import ast
from pathlib import Path
from threading import Lock
from types import SimpleNamespace

path = Path('/app/driver/wx.py')
source = path.read_text(encoding='utf-8')
old = '    def HasLogin(self):\n        with self._login_lock:\n            return self._haslogin\n'
new = '    def HasLogin(self):\n        with self._login_lock:\n            return self._haslogin or getStatus()\n'
assert source.count(old) == 1, 'Unexpected upstream HasLogin implementation'
source = source.replace(old, new, 1)
compile(source, str(path), 'exec')

# Reproduce a recreated process with persisted login and verify expired credentials stay logged out.
method = next(node for node in ast.walk(ast.parse(source))
              if isinstance(node, ast.FunctionDef) and node.name == 'HasLogin')
module = ast.Module(body=[method], type_ignores=[])
for memory_login, persisted_login, expected in [(False, True, True), (False, False, False), (True, False, True)]:
    namespace = {'getStatus': lambda: persisted_login}
    exec(compile(ast.fix_missing_locations(module), '<login-recovery>', 'exec'), namespace)
    instance = SimpleNamespace(_haslogin=memory_login, _login_lock=Lock())
    assert namespace['HasLogin'](instance) is expected
path.write_text(source, encoding='utf-8')
print('WeRSS login recovery: recreated, logged-out, and active-session checks passed')
