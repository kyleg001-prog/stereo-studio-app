"""Optional fresh setup step. Move the unused DA3 export import into its function."""
from pathlib import Path
from importlib.metadata import distribution
import sys
d=distribution('depth-anything-3')
assert d.version=='0.1.1' and sys.prefix!=sys.base_prefix
f=Path(d.locate_file('depth_anything_3/api.py')).resolve()
if not f.is_relative_to(Path(sys.prefix).resolve()) or Path(sys.prefix).name!='venv':
    raise ValueError('Use only the dedicated V9 worker venv.')
s=f.read_text(encoding='utf8')
line='from depth_anything_3.utils.export import export'
call='        export(prediction, export_format, export_dir, **kwargs)'
if '\n'+line+'\n' not in s:
    print('No top-level export import. Left unchanged.');sys.exit(0)
if s.count(call)!=1:raise RuntimeError('Unexpected DA3 build. No changes.')
t=s.replace('\n'+line+'\n','\n').replace(call,'        '+line+'\n'+call)
compile(t,str(f),'exec')
backup=f.with_suffix('.py.before-v9')
if not backup.exists():
    with backup.open('xb') as out:out.write(f.read_bytes())
# uv may have hardlinked the original to its package cache. Replace just this name.
tmp=f.with_suffix('.py.studio-tmp')
tmp.write_text(t,encoding='utf8')
tmp.replace(f)
print('Deferred optional DA3 export dependencies in',f)
