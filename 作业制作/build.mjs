import {Presentation,PresentationFile} from '@oai/artifact-tool';
import path from 'node:path';
import fs from 'node:fs/promises';
import {pathToFileURL} from 'node:url';
const root=path.resolve('..'),skill=process.env.SKILL_DIR;
const ref=async s=>await import(pathToFileURL(path.join(skill,'container_tools',s)).href);
const {defineLayoutSlot,fillLayoutSlot,addSlideNumber}=await ref('native_layout_slots.mjs');
const {makeSpeakerNotesParagraphs} =await ref('artifact_tool_utils.mjs');
const family='Microsoft YaHei',ink='#163455',blue='#195BD2',teal='#007964',gray='#465F78',paper='#FFFFFF',mist='#F2F7FE';
const fontPolicy={basis:'design',families:[family]};
const ppt=Presentation.create({slideSize:{width:1280,height:720}});
const at=(left,top,width,height)=>({left,top,width,height});
const style=(pt,color=ink,bold=false,alignment='left')=>({typeface:family,fontSize:pt+'pt',color,bold,alignment,verticalAlignment:'middle',insets:0,wrap:'none',autoFit:'none'});
function txt(s,name,t,x,y,w,h,pt=19,color=ink,bold=false,align='left'){
 if(/^(Title|Subtitle|Panel heading)/.test(name)&&/[。.]$/.test(t))throw Error(t);
 const el=s.shapes.add({name,geometry:'textbox',position:at(x,y,w,h),fill:'none',line:{fill:'none',style:'solid',width:0}});
 el.text=t; el.text.style=style(pt,color,bold,align);return el;
}
function lines(s,name,arr,x,y,w,pt=19,step=42,color=gray,bold=false,align='left'){
 arr.forEach((a,i)=>txt(s,name+' '+(i+1),a,x,y+step*i,w,step,pt,color,bold,align));
}
function head(s,t,x,y,w,pt=22,col=ink){txt(s,'Panel heading',t,x,y,w,49,pt,col,true)}
function notes(s,cues,sources){s.speakerNotes.text=makeSpeakerNotesParagraphs({cues,sources});}
async function img(s,f,alt,x,y,w,h,fit='contain'){
 const data=await fs.readFile(f);
 s.images.add({name:alt,alt,blob:data,contentType:f==='tonypi.png'?'image/jpeg':'image/png',fit,position:at(x,y,w,h)});
}
const mast=ppt.masters.add("内容页");
const layout=ppt.layouts.add("动作乐园"); layout.setParentLayoutId(mast.id);
const slot=defineLayoutSlot(layout,{name:'Title',type:'title',index:0,position:at(70,46,1152,82),style:style(33,ink,true)});
addSlideNumber(mast,{position:at(1176,657,45,38),style:style(13,gray,false,'right')});
function slide(title,bg=paper){
 if(/[。.]$/.test(title))throw Error(title);
 const s=ppt.slides.add({layoutId:layout.id});s.background.fill=bg;
 fillLayoutSlot(s,slot,title);return s;
}
{
 const cMaster=ppt.masters.add('封面');const cLayout=ppt.layouts.add('封面');cLayout.setParentLayoutId(cMaster.id);
 const cover=defineLayoutSlot(cLayout,{name:'Title',type:'title',index:0,position:at(78,233,570,121),style:style(53,ink,true)});
 const sub=defineLayoutSlot(cLayout,{name:'Subtitle',type:'subtitle',index:1,position:at(82,377,560,64),style:style(22,gray)});
 const s=ppt.slides.add({layoutId:cLayout.id});s.background.fill=paper;
 await img(s,'tonypi.png','Hiwonder TonyPi 产品图，白色人形机器人',640,0,640,720,'cover');
 fillLayoutSlot(s,cover,'小熙动作乐园');fillLayoutSlot(s,sub,'给一、二年级小朋友的动作模仿游戏');
 txt(s,'Project', 'TonyPi  机器人课程汇报',82,176,525,48,18,blue,true);
 notes(s,['同学甲开场。大家可以先把一只手伸向镜头，猜猜机器人会看到一条伸直的胳膊，还是弯起来的胳膊。我们调试时就在这里遇到了麻烦。','我们给这台机器人起名叫小熙。今天演示两种玩法，先让它学我们，再换我们学它。'],['小组项目《小熙动作乐园》及《陪伴机器人「小熙」应用设计方案》的目标用户部分。','封面为 Hiwonder 的 TonyPi 产品图，非小组实拍。https://www.hiwonder.com/products/tonypi']);
}
{
 const s=slide('喊一声“小熙”，就能选游戏',mist);
 lines(s,'Design story',['我们想让小朋友写完一页作业，站起来就能玩一会儿。','选游戏、开始和停止，都可以直接跟小熙说。'],72,150,1136,20,44);
 const dialogue=[['我','“你好，小熙。”'],['小熙','“好呀，玩魔法镜子！只动手，还是加上转头？”'],['我','“只动手。”'],['小熙','“好，我只学你的手臂。准备好了吗？”'],['我','“准备好了！”']];
 dialogue[0][1]='“小熙，我想玩魔法镜子。”';
 dialogue[1][1]='“好呀！只动手，还是加上转头？”';
 dialogue.forEach(([role,line],i)=>{
  const y=290+i*65;
  txt(s,'说话人 '+i,role,74,y,85,50,19,role==='我'?teal:blue,true);
  txt(s,'对话 '+i,line,166,y,548,50,20,ink,i===4);
 });
 await img(s,'right.png','游戏页面里举手打招呼的小熙',717,249,494,338);
 txt(s,'Dialogue caption','游戏对话节选',74,638,440,34,14,gray);
 notes(s,['同学甲可以找一位同学扮演小熙，把这段对话读一遍。实际操作时，先说“你好，小熙”，等它介绍玩法再报游戏名。','“聊聊天”是另外一个选项。两个动作游戏可以单独玩，不用等大模型回答。'],['fah_imitate/fah_dialogue.py 中的 GREETINGS、MIRROR、ARM，页面台词按口语缩写。','小熙形象来自项目网页 web/play.js 的动作提示图。']);
}
{
 const s=slide('“魔法镜子”里，我换动作，小熙接着学');
 await img(s,'pair.png','课堂演示截图。左侧骨架举手，右侧小熙做镜像动作',104,182,1072,496);
 txt(s,'Caption','先举左手，再把双臂打开。中间不用再说一次“开始”。',72,121,1110,39,18,gray);
 notes(s,['同学甲演示。面向小熙，先让它看清双肩和双手。举左手，再慢慢侧平举，最后放下双手。像照镜子一样，面对我们的机器人会举起对面的手。','图中是课堂演示的预设骨架和目标动作。真机版会持续读取摄像头，口令“停止”可以结束游戏。'],['02_双击体验两个游戏.html 的“魔法镜子”界面，使用示例坐标。','fah_imitate/fah_game.py 的 Session.mirror 与 fah_moves.py 的 arm_targets。']);
}
{
 const s=slide('“跟我学”里，轮到小熙出题',mist);
 await img(s,'reward.png','双手举高的例题和示例分数',74,163,443,484);
 lines(s,'How to play',['小熙先做一遍，听到“轮到你啦”再模仿。','一局有五轮，每轮可以选一到三个动作。'],577,169,640,19,45,ink);
 head(s,'同一道题，换个姿势试试',577,292,638,22);
 [['只举一只手','30 分'],['双臂斜着举','89 分'],['双手举高','100 分']].forEach(([a,b],i)=>{
  txt(s,'示例动作'+i,a,578,361+i*61,364,49,20);
  txt(s,'示例得分'+i,b,937,361+i*61,198,49,22,blue,true,'right');
 });
 lines(s,'Example scope',['这些分数来自预设姿势。真机会连续看一会儿，','取动作保持得最好的一段来打分。'],578,566,654,17,36,gray);
 notes(s,['同学甲可以先问大家，题目要举两只手，只举一只大概能拿几分？切到离线演示试一下。','这三个分数用项目里的同一个评分函数算出。举手题会参考手腕高度，允许小朋友稍微弯肘。每轮结束后，小熙也会换不同的鼓励语。'],['fah_imitate/fah_moves.py 的 score_pose、praise_for_round，fah_game.py 的 Session.practice 和 Session.copy。','示例任务 both。左右臂角度分别取 153° 和 0°、110° 和 110°、153° 和 153°。界面来自离线演示，没有采集儿童数据。']);
}
{
 const s=slide('小熙怎么知道我举了哪只手？');
 await img(s,'arm.png','左手抬高时的肩、肘、腕位置示意',69,183,553,415);
 const items=[['听懂口令','选好“魔法镜子”和“只动手”，','小熙听到“准备好了”才开始。'],['看清动作','摄像头拍到人后，MediaPipe 找到','肩膀、手肘和手腕的位置。'],['让手臂动起来','程序算出手臂抬了多高，再通过原厂接口','控制带动关节的小电机，也就是舵机。']];
 items.forEach(([h,a,b],i)=>{
  let y=154+i*161;head(s,h,676,y,520,21);lines(s,'讲解'+i,[a,b],677,y+54,544,18,38);
 });
 txt(s,'机身说明','电脑负责启动和看画面。关掉网页，小熙还能继续玩。',72,641,1120,40,18,teal,true);
 notes(s,['同学乙接着讲。请看图左边的三个点，下面是肩膀，中间是手肘，最高的是手腕。程序跟着这些位置的变化调整机器人手臂。','姿态识别和两个游戏都在机身运行。选择聊天时才需要把对话文字发给千问，云端回答不控制舵机。'],['fah_imitate_robot/pi_main.py 的 Body.tick、preview.py、viewer.py。','fah_imitate/fah_pose.py 的 PoseStream 和 extract、fah_robot.py 的 TonyPiRPC、fah_cloud.py。','骨架来自课堂演示预设坐标，仅用于说明。']);
}
{
 const s=slide('我明明在前伸，小熙怎么把胳膊弯了？',mist);
 txt(s,'Reason','手伸向镜头时，画面里的手腕和手肘会挤在一起，程序很容易看错。',72,137,1140,50,19,gray);
 await img(s,'plane.png','来自游戏界面的双臂侧平举动作',158,219,398,272);
 await img(s,'reach.png','来自游戏界面的双臂前伸动作',722,219,398,272);
 txt(s,'Panel heading 1','双臂向两侧打开',74,505,567,50,22,ink,true,'center');
 txt(s,'Panel heading 2','双手向镜头前伸',637,505,567,50,22,ink,true,'center');
 lines(s,'侧举修正',['看手臂向外张开的幅度，','忽略轻微的前后晃动。'],75,565,565,18,38,gray,false,'center');
 lines(s,'前伸修正',['再看手臂朝向和远近变化，','确认在前伸时，尽量保持肘部伸直。'],638,565,565,18,38,gray,false,'center');
 notes(s,['同学乙把手先向两侧打开，再向前伸。原来程序会把侧平举看成走路时的摆臂，也会把前伸误判成屈肘。','我们把这两个动作分开测，让 AI 分开计算向外和向前的幅度。遇到手腕遮住肘部的情况，还是可能看不准。'],['fah_imitate/fah_pose.py 的 _arm_angles，fah_moves.py 的 arm_targets。两张图均来自项目自带动作提示图。']);
}
{
 const s=slide('网页显示“完成”，机器人却没动');
 txt(s,'Lesson','我们后来每次都看两处，网页认出了什么，真机又做了什么。',72,145,1145,53,20,gray);
 const items=[['有时不抬手','用原厂接口发动作。手臂停稳后，再读一次关节位置。','如果读不到，页面会提示我们去看真机。'],['头总在抖','先让小熙记住人正对镜头的样子。连续两帧都往同一边转，','而且幅度足够大，它才跟着转。'],['转弯后多走一步','改用机器人自带的左转、右转动作。转完先停住，','等人把肩膀转回来，再判断要不要走。']];
 items.forEach(([a,b,d],i)=>{
  const y=255+i*129;txt(s,'现象'+i,a,73,y,318,54,22,blue,true);
  lines(s,'处理'+i,[b,d],392,y,815,18.5,43,ink);
 });
 notes(s,['同学乙先讲一次联调经历。早期画面已经识别出举手，机器人却没有跟上。大家发现，“识别到”和“做到了”要分开验证。','我们请 AI 把手臂位置检查和转头过滤写进程序，再用相同的动作试一次。回读只能辅助判断，最后还得看实物。'],['小组调试记录中的串口未打开、未读到舵机、转头抖动和转向后多走一步问题。','fah_imitate/fah_game.py 的 ArmMonitor、Session.mirror，fah_moves.py 的 HeadTracker、StepDetector、GAITS。']);
}
{
 const s=slide('接上真机后，我们看到了什么？',mist);
 txt(s,'Frame rate','约 15 帧/秒',68,198,548,128,50,blue,true);
 lines(s,'Measure',['电脑预览画面为 640 × 480。','我们连续观察了 3 秒，','看到了 43 帧不同的画面。'],74,357,521,19.5,46,ink);
 txt(s,'Scope','这是画面更新速度，不能当作动作准确率。',74,523,550,47,16,gray);
 head(s,'试过的操作',673,186,495,22);
 lines(s,'Test',['打开“魔法镜子”，能看到骨架变化，','动作指令的计数也在更新。','切换标签页再回来，画面会恢复。'],674,250,541,18,41);
 head(s,'还有限制',673,421,495,22);
 lines(s,'Limit',['一次只跟一个人。多人入镜会暂停跟随。','走路要由大人确认，课堂上先演示手臂。','这版没有安排跳跃或单腿站立。'],674,486,559,18,41);
 notes(s,['同学丙补充实测情况。我们在同一个局域网里看机器人传回的画面，有一段三秒的测试读到了四十三个不同的时间戳。网速和光线都会影响现场效果。','本次没有组织小学生做大规模试用，也没有统计识别准确率。课堂演示时，先清出手臂周围的空间，只选“只动手”。'],['项目联调记录。机身预览 640 × 480，页面显示约 15 帧/秒，魔法镜子运行期间三秒采样观察到 43 个不同画面时间戳。','fah_imitate_robot/viewer.js、pi_main.py，fah_imitate/fah_dialogue.py 的行走确认及游戏状态。']);
}
{
 const s=slide('三位同学和 AI 怎么分工？');
 txt(s,'Working method','我们把遇到的问题讲给 AI，拿到代码后，再让小熙做一遍同样的动作。',74,141,1130,50,19.5,gray);
 const jobs=[['同学甲','设计玩法','选适合低年级的动作，试一遍语音口令。'],['同学乙','调试机器人','看真机有没有跟上，记录误判和抖动。'],['同学丙','测试和汇报','检查评分、整理演示材料，记录测试结果。'],['AI','全程编写代码','根据反馈改程序，写测试、说明和汇报初稿。']];
 jobs.forEach(([r,h,detail],i)=>{
  let y=238+i*81;txt(s,'人员'+i,r,76,y,157,53,21,i===3?teal:blue,true);txt(s,'职责'+i,h,256,y,272,53,19.5,ink,true);txt(s,'任务'+i,detail,540,y,673,53,18.5,ink);
 });
 lines(s,'示例',['比如发现“转弯后多走了一步”，我们先说清楚想让它停在哪儿。','AI 改完代码，我们再分别试左转和右转。'],76,586,1100,17.5,38,gray);
 notes(s,['同学丙收尾。三个人把需求和真机表现说具体，AI 负责把逻辑写成程序，大家再判断改得对不对。','如果现场没有机器人，双击离线演示文件，邀请一位同学点“跟我学”，看看只举一只手和举起双手得分差多少。'],['三位同学按玩法、真机、测试汇报划分角色，使用甲乙丙代称。具体分工为建议，按小组实际情况调整。','小组与 AI 的项目对话和多轮代码调试记录。']);
}
const candidate=path.resolve('draft.pptx');
await (await PresentationFile.exportPptx(ppt)).save(candidate);
await fs.writeFile('policy.json',JSON.stringify(fontPolicy));
console.log('draft slides',ppt.slides.items.length);
