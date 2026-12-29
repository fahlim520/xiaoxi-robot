from pathlib import Path
import sys, zipfile, os, subprocess, json, re, io, ast, hashlib, tempfile
from xml.etree import ElementTree as ET
here=Path(__file__).resolve().parent
root=here.parent; out=root/'小熙课程作业'
pack=out/'小熙动作乐园'
sub=pack/'04_核心源码'
archive=out/'小熙动作乐园_课程作业.zip'
sensitive=(root/'tonypi2025'/'Functions'/'fah_imitate'/'fah_start.bat').read_text('utf8')
values=dict(re.findall(r'(?mi)^set "([A-Z_]+)=([^"\r\n]*)"',sensitive))
deny=[values[k].encode() for k in ['KEY','ROBOT_PASS','ROBOT_IP'] if len(values.get(k,''))>4]
deny.extend([str(P).encode('utf8') for P in (Path.home(),Path.home().as_posix())])
deny.extend([os.environ[k].encode('utf8') for k in ('FAH_QWEN_API_KEY','ROBOT_PASS') if len(os.environ.get(k,''))>4])
deny.extend([b'-----BEGIN '+kind+b' PRIVATE KEY-----' for kind in (b'OPENSSH',b'RSA',b'EC')])
def verify(name,data):
 if name.endswith(('.pptx','.task')):
  with zipfile.ZipFile(io.BytesIO(data)) as z:
   for item in z.namelist():
    if item.endswith(('.xml','.rels','.txt','.json')):verify(name+'#'+item,z.read(item))
 if any(key in data for key in deny):raise RuntimeError('sensitive value in '+name)
 if name.endswith(('.html','.py','.js','.bat','.md','.txt','.json','.xml','.rels','.css')):
  assert not re.search(rb'(?:sk-|st-)[a-zA-Z0-9._-]{24,}',data),name
  if name.endswith('.py'):ast.parse(data.decode('utf8'))
 if name.endswith('.bat'):assert not re.search(rb'(?<!\r)\n',data)
files=sorted(f for f in pack.rglob('*') if f.is_file())
for f in files:
 assert f.suffix.lower() in ['.pptx','.pdf','.py','.bat','.js','.html','.css','.mp3','.txt','.task','.ico','.json'] or f.name=='.gitignore',f
 assert f.name not in ('fah_start.bat','robot.json') and not f.is_symlink()
 verify(str(f.relative_to(pack)),f.read_bytes())
print('privacy & file check passed for',len(files),'files',flush=True)
with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=7) as z:
 for f in files:z.write(f,f.relative_to(out).as_posix())
with tempfile.TemporaryDirectory(dir=here,prefix='验收_') as td:
 with zipfile.ZipFile(archive) as z:
  assert z.testzip() is None
  assert len(z.namelist())==len(set(z.namelist()))
  z.extractall(td)
 extracted=Path(td)/pack.name
 for f in files:assert f.read_bytes()==(extracted/f.relative_to(pack)).read_bytes()
 def go(args,cwd):
  env=os.environ.copy()
  for k in ['ROBOT_IP','ROBOT_USER','ROBOT_PASS','FAH_QWEN_API_KEY','DASHSCOPE_API_KEY']:env.pop(k,None)
  subprocess.run([sys.executable,'-B','-X','utf8',*args],cwd=cwd,env=env,check=True,timeout=55)
 code=extracted/sub.name
 go(['run_tests.py'],code)
 go(['评分示例.py'],code)
 go(['prepare_voice.py'],code)
 go(['-c',"""from launch import settings
try: settings()
except SystemExit as e: assert 'robot.json' in str(e)
else:raise Exception('expected missing config')
print('Unconfigured device blocked OK')"""],code/'fah_imitate_robot')
 from browser import browser
 with browser(next(extracted.glob('02*.html'))) as (send,js,snap):
  assert js("game.mode==='mirror'&&game.pose[0]===153")
  js("document.querySelector('[data-action=plane]').click()")
  assert js("game.pose[0]===90&&game.pose[2]===90")
  js("$('copy').click()")
  for a,n in [('rest',0),('left',30),('almost',89),('both',100)]:
   assert js("document.querySelector('[data-action="+a+"]').click();$('points').textContent")==str(n)+' 分'
  assert js('performance.getEntriesByType("resource").length')==0
 print('unzipped demo OK')
 print('ready',archive,archive.stat().st_size)
