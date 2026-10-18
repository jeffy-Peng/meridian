from pathlib import Path
import re
import subprocess

context = Path('/home/ubuntu/meridian-upload/werss-login-recovery')
subprocess.run(['docker', 'build', '--network=none', '-t', 'meridian-werss:login-recovery-20261011', str(context)], check=True)
image = subprocess.check_output(['docker', 'image', 'inspect', 'meridian-werss:login-recovery-20261011',
                                 '--format', '{{.Id}}'], text=True).strip()
assert re.fullmatch(r'sha256:[0-9a-f]{64}', image)
env = Path('/etc/meridian/meridian.env')
source = env.read_text(encoding='utf-8')
source, count = re.subn(r'^WECHAT_WERSS_IMAGE=.*$', 'WECHAT_WERSS_IMAGE=' + image, source, flags=re.M)
assert count == 1
env.write_text(source, encoding='utf-8')
env.chmod(0o600)
subprocess.run(['docker', 'compose', '--env-file', str(env), '-f', '/opt/meridian/current/compose.yaml',
    '-f', '/opt/meridian/current/deploy/cloud/compose.wechat.yaml', 'up', '-d', '--no-deps', 'werss'], check=True)
print('WeRSS immutable recovery image installed: ' + image)
