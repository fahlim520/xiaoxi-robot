from pathlib import Path
import base64,websocket,subprocess,tempfile,time,json,urllib.request
from contextlib import contextmanager

@contextmanager
def browser(path):
 with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
  proc=subprocess.Popen([r"C:\Program Files\Google\Chrome\Application\chrome.exe","--headless=new","--remote-debugging-port=0","--user-data-dir="+td,"--disable-extensions","--disable-background-networking","--no-first-run","--remote-allow-origins=*","--window-size=1260,1090","about:blank"],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
  try:
   for i in range(80):
    if (Path(td)/'DevToolsActivePort').exists():break
    time.sleep(.1)
   port=(Path(td)/'DevToolsActivePort').read_text().splitlines()[0]
   http=urllib.request.build_opener(urllib.request.ProxyHandler({}))
   addr=next(t['webSocketDebuggerUrl'] for t in json.load(http.open(f'http://127.0.0.1:{port}/json')) if t['type']=='page')
   ws=websocket.create_connection(addr,timeout=8); idx=0
   errors=[]
   def send(m,**args):
    nonlocal idx
    idx+=1
    ws.send(json.dumps(dict(id=idx,method=m,params=args)))
    while True:
     data=json.loads(ws.recv())
     if data.get('method')=='Runtime.exceptionThrown':errors.append(data['params']['exceptionDetails']['exception'].get('description','err'))
     if data.get('id')==idx:return data['result']
   def js(exp):
    result=send('Runtime.evaluate',expression=exp,returnByValue=True,userGesture=True)
    assert 'exceptionDetails' not in result,result
    return result['result'].get('value')
   def snap(name,selector=None):
    opts={}
    if selector:
     pos=js("document.querySelector('"+selector+"').getBoundingClientRect().toJSON()")
     opts['clip']={k:pos[k] for k in ['x','y','width','height']};opts['clip']['scale']=1.5
    Path(name+'.png').write_bytes(base64.b64decode(send('Page.captureScreenshot',format='png',captureBeyondViewport=True,**opts)['data']))
   send('Runtime.enable');send('Page.enable');send('Page.navigate',url=path.resolve().as_uri())
   time.sleep(.9)
   yield send,js,snap
   assert not errors,errors
   ws.send(json.dumps(dict(id=99999,method='Browser.close')));ws.close()
   proc.wait(4)
  finally:
   if proc.poll() is None:proc.terminate()
if __name__=='__main__':
 file=next(Path('../小熙课程作业/小熙动作乐园').glob('02*.html'))
 with browser(file) as (send,js,snap):
  print(js("[document.title,$('caption').textContent,$('title').textContent,document.documentElement.scrollWidth]"))
  snap('mirror');snap('pair','.play');snap('arm','#skeleton')
  for m in ('left','right','both','plane','rest'):
   js("document.querySelector('[data-action="+m+"]').click()")
   assert js("game.pose.every((n,i)=>n===presets."+m+"[i])")
   js("artist=Array.from({length:8},(_,i)=>game.pose[i]||0)")
   time.sleep(.53)
   Path(m+'.png').write_bytes(base64.b64decode(js("$('bot').toDataURL().split(',')[1]")))
  js("game.pose=presets.reach;artist=game.pose.slice()")
  time.sleep(.75)
  Path('reach.png').write_bytes(base64.b64decode(js("$('bot').toDataURL().split(',')[1]")))
  js("$('copy').click();artist=Array.from({length:8},(_,i)=>game.pose[i]||0)");time.sleep(.8)
  snap('quiz');snap('reward','.coach')
  for a,n in [('rest',0),('left',30),('almost',89),('both',100)]:
   assert js("document.querySelector('[data-action="+a+"]').click();$('points').textContent")==str(n)+' 分'
  js("$('mirror').click()")
  send('Emulation.setDeviceMetricsOverride',width=390,height=844,deviceScaleFactor=1,mobile=True)
  time.sleep(.3);print(js("[document.documentElement.scrollWidth, innerWidth,performance.getEntriesByType('resource').length]"))
  print('demo passed')
