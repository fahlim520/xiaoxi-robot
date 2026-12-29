"""使用提交版玩法、示意坐标和原网页绘制函数，制作单文件课堂演示。"""
from pathlib import Path
import sys,json
root=Path(__file__).resolve().parent.parent/'小熙课程作业'/'小熙动作乐园'
src=root/'04_核心源码'/'fah_imitate'
sys.path.insert(0,str(src))
from fah_moves import POSES, score_pose
import fah_dialogue as talk

web=src/'web'
tpl=(web/'play.html').read_text('utf8')
js=(web/'play.js').read_text('utf8')
css=(web/'play.css').read_text('utf8')
logo=tpl[tpl.index('<div class="brand">'):tpl.index('<div class="tools">')]
scene=tpl[tpl.index('<div class="scene">'):tpl.index('<div class="guide">')]
skeleton=js[js.index('const bones ='):js.index('async function poll()')]
paint=js[js.index('const c = $("bot")'):js.rindex('if (!viewOnly) {')]
actions={key:list(POSES[key][1]) for key in ('rest','left','right','both','plane','reach')}
actions['almost']=[110,0,110,0,0,0]
scores={key:score_pose("both",a[:4],None) for key,a in actions.items()}
print(scores)
page='''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; connect-src 'none'">
<title>小熙动作乐园 · 课堂演示</title><style>'''+css+'''
body{padding-bottom:20px}header{padding:19px 0 15px}.chip{font-size:15px}nav{margin:0 auto 16px}
.camera,.coach{justify-content:flex-start}.camera{padding:14px}.coach{padding:14px}
.caption{justify-content:center;font-size:19px;font-weight:bold;color:#163455;padding-top:12px}
#guide{margin:15px auto 0;text-align:center}#title{font-size:26px}#hint{font-size:17px}
#actions{display:flex;gap:10px;flex-wrap:wrap;justify-content:center;margin-top:18px}
#actions button{border:1px solid #b6d1ff;border-radius:14px;background:white;font-size:18px;padding:11px 20px}
#actions button.sel{color:white;background:#1857c8}#actions button:focus-visible,nav button:focus-visible{outline:3px solid #ed9e26}
.screen{background:#163455}#tracking{font-size:17px}.tips{font-size:17px;justify-content:center;background:#e7f1ff;margin-top:14px}
#help{color:#3a5779;text-align:center;font-size:15px;margin:14px 0 0}
#modeHelp{text-align:center;color:#436084;font-size:17px;margin:0 0 15px}
#tracking{top:auto;bottom:13px;font-size:14px}
@media(min-width:861px) and (max-height:860px){header,main{width:min(898px,94vw)}header{padding:9px 0 5px}nav{margin-bottom:7px}#modeHelp{margin:0 0 9px}#actions{margin-top:11px}#actions button{font-size:16px;padding:8px 16px}.tips{margin-top:10px;padding:9px}#help{margin-top:9px}}
#points,.tag{font-size:18px}#skeleton{width:100%;height:100%}
@media(max-width:860px){#actions{gap:6px}#actions button{font-size:15px;padding:7px 10px}#modeHelp{font-size:14px}.caption,#hint{font-size:15px}#title{font-size:19px}#points,.tag{font-size:13px}}
@media(max-width:480px){nav button{padding:7px 10px;font-size:14px}.chip{font-size:11px;padding:7px 6px}.brand svg{display:none}.tips{font-size:14px}}
</style></head><body><header>'''+logo+'''<span class="chip">离线演示（示例数据）</span></header>
<main><nav aria-label="选择玩法"><button id="mirror">魔法镜子</button><button id="copy">跟我学</button></nav>
<p id="modeHelp"></p><section class="play">
<section class="camera card"><div class="screen">
<canvas id="skeleton" width="640" height="480" aria-label="玩家姿态示例"></canvas>
<span class="badge" id="tracking"></span><span id="fps" hidden></span><span id="waitText" hidden></span>
</div><div class="caption" id="caption"></div><input hidden checked type="checkbox" id="bones"></section>
<section class="coach card">'''+scene+'''<div id="guide"><h2 id="title"></h2><div id="hint"></div></div></section>
</section><div id="actions"></div>
<div class="tips" id="comment" role="status"></div>
<p id="help">本页用预设动作演示玩法，不连接真机，不调用摄像头、麦克风或云服务。真机一局共五轮。</p></main>
<script>
const $=id=>document.getElementById(id);
let game={},mode='mirror',speech=null,pose={},ignored=false,demo=false,problem='',cameraProblem='';
const video={hidden:false};
''' + skeleton + paint + '''
const presets='''+json.dumps(actions)+''',scores='''+json.dumps(scores)+''';
const labels={rest:"放下双手",left:"举左手",right:"举右手",both:"双手举高",plane:"双臂平举",almost:"双臂斜举",reach:"向前伸手"};
function player(action){
 const p=Array(33).fill(null);
 p[0]=[.50,.22]; p[11]=[.386,.337];p[12]=[.614,.337];
 p[23]=[.433,.594];p[24]=[.567,.594];p[25]=[.411,.762];p[26]=[.589,.762];p[27]=[.394,.922];p[28]=[.606,.922];
 for(const [side,sgn] of [[0,-1],[1,1]]){
  const a=presets[action][side*2]*Math.PI/180;
  const x=p[11+side][0],y=p[11+side][1];
  for(const step of [1,2]) p[11+side+step*2]=[x+sgn*(.114*Math.sin(a)+.02)*step,y+.152*Math.cos(a)*step];
 }
 return p;
}
function choose(action) {
 const mirror=mode==='mirror',n=scores[action];
 pose={people:1,arms:presets[action].slice(0,4),points:player(action)};
 game={active:true,mode:mode,phase:mirror?'mirror':'demo',pose:presets[mirror?action:'both'],walk:false,head:false};
 drawCamera();$('tracking').textContent="玩家动作示意";
 $('caption').textContent='我做的动作是'+labels[action];
 $('round').textContent=mirror?"魔法镜子":"跟我学";
 $('title').textContent=mirror?'我在跟着你':'题目是双手举高';
 $('points').textContent=mirror?'':n+' 分';
 $('hint').textContent=mirror?'你换一个动作，我接着学。':(n>=85?'漂亮，三颗星！':n>=62?'做得不错呀！':n>=35?'有点像啦！':'慢慢来，我陪你。');
 $('comment').textContent=mirror?'左边是玩家的骨架，右边是小熙要做的动作。':'示例分数来自项目里的评分函数。真机会在连续画面里选出表现最好的一段。';
 for(const el of $('actions').children){let yes=el.dataset.action===action;el.classList.toggle('sel',yes);el.setAttribute('aria-pressed',String(yes))}
}
function openGame(key){
 mode=key;
 for(let id of ['mirror','copy']){$(id).classList.toggle('chosen',mode===id);$(id).setAttribute("aria-pressed",String(mode===id))}
 let mirror=mode==='mirror';
 $('modeHelp').textContent=mirror?'点下方的动作，看看小熙怎么跟着变。':'小熙先举双手。换几种姿势试一试，哪种得分更高？';
 $('actions').replaceChildren();
 for(let action of mirror?['left','right','both','plane','rest']:['rest','left','almost','both']){
  let b=document.createElement('button');b.textContent=labels[action];b.dataset.action=action;b.onclick=()=>choose(action);$('actions').append(b);
 }
 choose(mirror?'left':'almost');
}
$('mirror').onclick=()=>openGame('mirror');$('copy').onclick=()=>openGame('copy');
openGame('mirror'); artist=Array.from({length:8},(_,i)=>game.pose[i]||0); requestAnimationFrame(paint);
</script></body></html>'''
(root/'02_双击体验两个游戏.html').write_text(page,'utf8')
