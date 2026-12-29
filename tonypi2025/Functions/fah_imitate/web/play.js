"use strict";
// 机身预览只复用绘图与信息面板。游戏会话和收音始终由机身自己维护。
const viewOnly = document.documentElement.hasAttribute("data-onboard-view");
const $ = id => document.getElementById(id);
const all = selector => Array.from(document.querySelectorAll(selector));
const modes = all("[data-mode]"), tests = all("[data-action]");
let mode = "mirror", owner = null, starting = false, running = false;
let health = {}, game = {}, pose = {}, problem = "", message = "", pollError = "";
let scene = "", speechKey = "", ignored = false, sound = true;
let readyVoiceTimer;
const voiceTab = Array.from(crypto.getRandomValues(new Uint32Array(4))).join("-");
let speech = null, listen = true, resetVoice = false, trialEnded = false;
let demo = false, demoSide = -1, demoVersion = 0, demoReset = false, demoUntil = 0;
const phaseName = {init:"准备中",ready:"站好啦",mirror:"持续跟随",reconnect:"正在重连",gait:"行走中",demo:"看小熙",try:"轮到你",
  wait:"等一等",reward:"这一轮",finish:"挑战完成",manual:"单次测试",stop:"已停止",settle:"收步中",error:"请检查",done:"单次测试"};
const tips = {
  mirror:"先放下双手站好，再把手臂向两侧张开，放下后朝镜头伸直。你举左手，小熙会像镜子一样举起对面的手。请保持页面在前台。",
  walk:"等“已就绪”后，右肩向前是左转，左肩向前是右转。转肩停半秒，转完原地停住。双肩回正并站稳后，再靠近或远离镜头来前进或后退。请大人看护，清空周围。",
  copy:"先看小熙的示范。听到“轮到你”后，按顺序模仿，每个动作保持半秒。每局五轮，每轮最多三颗星。"
};
function silence() {
  clearTimeout(readyVoiceTimer);
  gameVoice.stop();
}
function speakPhase(g) {
  if (g.mode === "manual") return;
  if (g.mode === "mirror" && !["ready","mirror","error","stop"].includes(g.phase)) return;
  const key = [g.phase,g.round,g.step].join("-");
  if (!sound || key === speechKey) return;
  clearTimeout(readyVoiceTimer);
  speechKey = key;
  switch (g.phase) {
    case "ready":
      readyVoiceTimer = setTimeout(() => gameVoice.play("看镜头，放下手"), 800);
      break;
    case "mirror": gameVoice.play("开始跟随"); break;
    case "demo":
    case "reward": gameVoice.play(g.title); break;
    case "try": gameVoice.play(g.step === 1 ? "轮到你啦" : g.title); break;
    case "finish": gameVoice.play("五轮挑战完成","平均"+g.average+"分","给自己鼓鼓掌吧"); break;
    case "error":
    case "stop": silence(); break;
  }
}
$("voice").onclick = () => {
  sound = !sound;
  $("voice").setAttribute("aria-pressed", String(sound));
  if (speech) return;
  if (!sound) silence();
  else {
    gameVoice.unlock();
    gameVoice.play("一起玩吧");
  }
};

function drawTalk(info) {
  speech = info;
  if (!info) return;
  $("talk").hidden = false;
  document.body.classList.toggle("trial", info.test);
  $("talk").classList.toggle("speaking", !!info.speaking);
  $("mic").disabled = !!info.other;
  $("mic").setAttribute("aria-pressed",String(listen && !info.other));
  $("mic").title = listen ? "关闭麦克风" : "打开麦克风";
  $("micState").textContent = info.other ? "另一页正在使用" : !listen ? "麦克风已关" :
    info.error ? "语音需要检查" : info.thinking ? "小熙在想" : info.speaking ? "小熙在说话" : !info.ready ? "准备语音中…" :
    info.stage === "sleep" ? "等待唤醒" : "正在听你说";
  $("meter").firstElementChild.style.transform = "scaleX("+((listen && info.level || 0)/100)+")";
  $("restartTalk").hidden = !listen || info.other || info.stage === "sleep";
  $("heard").hidden = !info.heard || !listen;
  $("heard").textContent = "你说　"+(info.heard || "");
  const playing = info.stage === "playing";
  const mirror = info.mode === "mirror";
  const hints = {
    sleep:info.test ? "请打开电脑声音，试着说「你好，小熙」" : "电脑麦克风收音，小熙会用自己的喇叭回答",
    choose:"可以说「魔法镜子」「跟我学」或「聊聊天」。聊天时会把对话文字发给千问。",
    chat:"可以问「你最喜欢什么动物？」。说游戏名去玩，说「停止」结束聊天。",
    setup:mirror ? "可以说「只动手」「加上转头」或「一起走路」" : "可以说「一个动作」「两个动作」或「三个动作」",
    confirm:info.settings?.walk ? "大人确认安全后，说「确认走路」" : "可以说「准备好了」或「换个游戏」",
    playing:(info.test && !mirror ? "说「下一题」听新题。 " : "")+"随时可以说「暂停」「换个游戏」或「停止」",
    paused:"说「继续」重新开始，或者「换个游戏」",again:"可以说「再来一局」或「换个游戏」"
  };
  $("reply").textContent = info.other ? "请回到正在对话的页面" : !listen ? "语音对话已关闭" :
    info.reply || info.error || "对我说「小熙」";
  $("sayExample").textContent = info.other ? "关闭另一页后会自动接入" : !listen ? "点麦克风图标就能继续" :
    info.error && info.reply ? info.error :
    info.thinking ? "说「停止」可以取消这次回答" :
    info.speaking ? "等我说完，换你来回答" : !sound ? "声音已关闭，点右上角的喇叭取消静音" :
    !info.ready ? "正在电脑上加载中文语音识别" : hints[info.stage];
  if (info.test) {
    $("voiceSteps").hidden = false;
    $("exitTrial").hidden = false;
    $("footnote").textContent = "试玩不连接机器人和摄像头。选择「聊聊天」后，对话文字会发给千问，按用量计费。";
    $("round").textContent = info.example || (info.stage==="chat" ? "聊聊天" : playing ? "魔法镜子" : "小熙");
    $("points").textContent = info.thinking ? "让我想想" : info.speaking ? "我在说" : "";
    const index = ["sleep","choose","setup","confirm"].indexOf(info.stage);
    all("#voiceSteps>div").forEach((el,i)=>el.classList.toggle("current",i===index));
    $("voiceSteps").classList.toggle("chatting",info.stage==="chat");
  }
}
$("mic").onclick = () => {listen = !listen;};
$("restartTalk").onclick = () => {if (running) stop(); else resetVoice = true;};
$("exitTrial").onclick = async () => {
  if (!speech?.test) return;
  listen = false;
  $("exitTrial").disabled = true;
  try {
    const res = await fetch("/api/local/stop",{method:"POST",headers:{"X-Fah-Local":"stop-trial"}});
    if (!res.ok) throw new Error();
    trialEnded = true;
    $("connection").textContent = "试玩已退出";
    $("connection").className = "chip";
    $("voice").hidden = $("exitTrial").hidden = $("voiceSteps").hidden = true;
    $("talk").classList.remove("speaking");
    $("talk").querySelector(".talkTop").hidden = $("heard").hidden = true;
    $("reply").textContent = "下次再一起玩吧！";
    $("sayExample").textContent = "可以关掉这个页面了。再次试玩，请双击桌面上的「小熙语音试玩」。";
    $("round").textContent = "小熙";
    $("points").textContent = "";
    speech = {test:true};
  } catch {
    $("exitTrial").disabled = false;
    $("exitTrial").textContent = "未能退出，请重试";
  }
};

async function request(path, data, timeout=2500) {
  if (viewOnly) throw new Error("机身画面仅供观看");
  const ctrl = new AbortController(), timer = setTimeout(() => ctrl.abort(),timeout);
  try {
    const res = await fetch("/api/"+path,{cache:"no-store",signal:ctrl.signal,
      ...(data ? {method:"POST",headers:{"Content-Type":"application/json","X-Fah-Voice":"1"},body:JSON.stringify(data)} : {})});
    const result = await res.json();
    if (!res.ok || !result.ok) throw new Error(result.error || "连接失败");
    return result;
  } finally {
    clearTimeout(timer);
  }
}
function notice(text) {
  $("notice").hidden = !text;
  $("notice").textContent = text;
}
function resetDemo() {
  demoVersion++;
  demoReset = true;
  demoUntil = 0;
  $("demoStatus").classList.remove("success");
  $("demoStatus").textContent = "请先正对镜头站稳";
  $("demoAngle").textContent = "等待双肩入镜";
  $("demoGoal").textContent = "";
  $("demoMeter").firstElementChild.style.left = "50%";
}
function chooseSide(side) {
  demoSide = side;
  const right = side > 0;
  $("turnDemo").classList.toggle("right",right);
  $("demoLeft").setAttribute("aria-pressed",String(!right));
  $("demoRight").setAttribute("aria-pressed",String(right));
  $("demoMove").textContent = right ? "左肩向前，右肩向后" : "右肩向前，左肩向后";
  $("demoLeftLabel").textContent = right ? "向前" : "向后";
  $("demoRightLabel").textContent = right ? "向后" : "向前";
  demoUntil = 0;
  $("demoStatus").classList.remove("success");
  $("demoStatus").textContent = "先把双肩转回正面";
}
function openDemo(open) {
  if (open && (running || starting || mode !== "mirror")) return;
  demo = open;
  $("turnDemo").hidden = !open;
  $("demoOpen").setAttribute("aria-expanded",String(open));
  $("checks").hidden = $("tips").hidden = open;
  if (open) resetDemo();
  else if (new URLSearchParams(location.search).get("demo")==="turn") {
    const url = new URL(location.href);
    url.searchParams.delete("demo");
    history.replaceState(null,"",url);
  }
  drawPanel();
  if (open) {
    $("demoLeft").focus({preventScroll:true});
    if (window.innerWidth <= 860) $("turnDemo").scrollIntoView({block:"nearest"});
  } else if (!game.active && !$("walk").checked) {
    $("hint").textContent = "先打开「转肩和走路」，再点「开始跟随」。";
  }
}
function drawDemo(reading) {
  if (!demo || !reading) return;
  const {angle,goal,intent,status,rearming} = reading;
  const meter = $("demoMeter"), hint = $("demoStatus");
  const pos = v => (50 + Math.min(25,Math.max(-25,v))*2) + "%";
  meter.style.setProperty("--left",pos(-goal));
  meter.style.setProperty("--right",pos(goal));
  meter.firstElementChild.style.left = pos(angle || 0);
  $("demoGoal").textContent = "目标 " + (demoSide>0 ? "右" : "左") + goal + "°";
  $("demoAngle").textContent = angle == null ? "等待校准" :
    "你的转肩 " + (angle<0 ? "左" : angle>0 ? "右" : "") + Math.abs(angle) + "°";
  if (angle == null) demoUntil = 0;
  if (intent) {
    const side = intent === "turn_left" ? -1 : intent === "turn_right" ? 1 : 0;
    const success = side === demoSide;
    const label = side<0 ? "左转" : "右转";
    hint.textContent = !side ? "先别迈步，只转肩膀试试" :
      !success ? "刚才是"+label+"，回正后换另一边" :
      "识别到"+label+"，跟随时会转 "+$("turnSteps").value+" 次后停住";
    hint.classList.toggle("success",success);
    demoUntil = performance.now()+1800;
  } else if (performance.now() >= demoUntil) {
    hint.classList.remove("success");
    hint.textContent = angle == null || rearming || Math.abs(angle) > 8 ? status :
      "已就绪，"+(demoSide<0 ? "右肩" : "左肩")+"往镜头送一点";
  }
}
$("demoOpen").onclick = () => openDemo(true);
$("demoLeft").onclick = () => chooseSide(-1);
$("demoRight").onclick = () => chooseSide(1);
$("demoReset").onclick = resetDemo;
$("demoClose").onclick = () => openDemo(false);
function armLabel(g,side) {
  const name = side ? "右臂" : "左臂";
  if (!pose.arms && !pose.arm_parts?.[side]) return name+"待入镜";
  const spread=g.pose[2*side], bend=g.pose[2*side+1], swing=g.pose[6+side] || 0;
  const degrees = n => Math.round(Math.abs(n)/5)*5+"°";
  if (Math.abs(swing)>18 && Math.abs(swing)>spread)
    return name+(swing>0 ? "前伸" : "后摆")+degrees(swing);
  if (spread>18) return name+"侧举"+degrees(spread);
  if (Math.abs(bend)>25) return name+"屈肘"+degrees(bend);
  return name+"放下";
}
function options() {
  const copy = mode === "copy";
  $("walkOption").hidden = copy;
  $("demoOpen").hidden = copy || running || starting || demo;
  $("gaitSettings").hidden = copy || !$("walk").checked;
  $("aiOption").hidden = !copy;
  $("level").hidden = !copy;
  const mirror = game.active && game.mode === "mirror";
  const turns = (game.active && game.walk && game.turn_steps) || Number($("turnSteps").value);
  const walking = mirror ? game.walk : $("walk").checked;
  const back = mirror ? game.back_steps : Number($("backSteps").value);
  $("how").textContent = copy ? tips.copy : walking ?
    "一次转肩播放 "+turns+" 次原厂转向，一次后退走 "+back+" 步。"+tips.walk : tips.mirror;
  if (!copy && (mirror ? game.head : $("head").checked)) $("how").textContent += " 开始时平视镜头，再左右转头约 18°，也可以点头。";
  for (const el of modes) {
    const selected = el.dataset.mode === mode;
    el.classList.toggle("chosen",selected);
    el.setAttribute("aria-pressed",String(selected));
    el.disabled = running || starting || demo;
  }
  for (const id of ["head","walk","level","ai","turnSteps","backSteps"]) $(id).disabled = running || starting || demo;
  $("ai").disabled ||= !health.model_configured || !!health.mock_servo;
  $("aiOption").title = health.model_configured ? "只发送动作名称" : "未配置千问密钥，可用本地出题";
  const turnLabels = {turn_left:"左转",turn_right:"右转"};
  for (const el of tests) {
    const id = el.parentElement.dataset.switch;
    const action = el.dataset.action;
    if (turnLabels[action]) {
      el.textContent = turnLabels[action]+" × "+turns;
    }
    el.disabled = running || starting || demo || !!(id && (!$(id).checked || (id === "walk" && copy)));
  }
}
function drawMotion(g) {
  const box = $("motion");
  box.hidden = !g.active || g.mode !== "mirror" || !["mirror","gait","wait"].includes(g.phase);
  if (box.hidden) return;
  const turn = angle => (angle > 0 ? "右 " : angle < 0 ? "左 " : "") + Math.abs(angle)+"°";
  const step = $("shoulders"), head = $("headStatus");
  step.classList.toggle("off",!g.walk);
  head.classList.toggle("off",!g.head);
  const size = g.size_change == null ? "—" : (g.size_change>0 ? "+" : "") + g.size_change + "%";
  const shoulder = g.shoulder_angle == null ? g.walk_status || "等双肩入镜" :
    "转肩 "+turn(g.shoulder_angle)+" · 身体大小 "+size;
  step.textContent = !g.walk ? "转肩和走路未开启" : shoulder +
    (g.step_commands ? " · 最近已发"+g.last_step+"（共 "+g.step_commands+" 次）" : "");
  const angle = !g.head_ready ? "平视镜头，等待校准" : g.head_angle == null ? "未看清脸，保持原位" :
    (g.head_source === "face" ? "" : "估算 ") + turn(g.head_angle);
  head.textContent = !g.head ? "头部动作未开启" : "转头 "+angle +
    (g.head_pan == null ? "" : " · 水平目标 "+Math.abs(g.head_pan)+"%") +
    (g.simulation ? "" : " · 已发 "+(g.head_commands || 0)+" 次");
}
function drawPanel() {
  const active = !!game.active;
  running = active;
  const recent = !ignored && (active || game.mode === mode || game.mode === "manual");
  const g = recent ? game : {}, copy = mode === "copy";
  const armText = g.phase === "mirror" && g.pose ? armLabel(g,0)+" · "+armLabel(g,1) : "";
  const key = [mode,active,starting,demo,g.phase,g.round,g.step,g.title,g.hint,g.progress,g.seconds,
    g.head,g.walk,g.turn_steps,g.back_steps,g.action_group,g.gait_note,$("turnSteps").value,$("backSteps").value,
    g.shoulder_angle,g.size_change,g.walk_status,g.head_angle,g.head_ready,g.head_source,g.head_commands,g.head_pan,g.step_commands,g.last_step,
    armText,g.commands,g.verified,g.source,g.retry,g.warning,problem,pollError,message,health.servo_error,health.model_configured,$("walk").checked,$("head").checked].join("/");
  if (scene === key) return;
  scene = key;
  options();
  const idle = !g.phase || g.phase === "idle";
  $("settings").hidden = active;
  $("start").hidden = active;
  $("start").disabled = starting;
  $("start").querySelector("span").textContent = starting ? "准备中…" : copy ? "开始挑战" : "开始跟随";
  $("stop").hidden = !active;
  $("stopTest").hidden = !active;
  $("title").textContent = g.title || (copy ? "这次换你学我！" : "你来做，我来学！");
  $("hint").textContent = g.hint || (copy ? "看我做动作，再跟着做，一起收集星星。" : "先选想跟随的动作，开始后正对镜头站稳。");
  const turning = g.phase === "gait" && ["turn_left","turn_right"].includes(g.action_group);
  $("round").textContent = turning ? "转向中" : (g.round ? g.round + " / 5 · " : "") + (phaseName[g.phase] || "小熙");
  $("points").textContent = g.phase === "try" ? Math.ceil(g.seconds) + " 秒" :
    g.phase === "reward" ? "★".repeat(g.stars)+"☆".repeat(3-g.stars) :
    g.scores?.length ? g.scores.at(-1)+" 分" : "";
  $("bar").hidden = !["ready","try"].includes(g.phase);
  $("bar").firstElementChild.style.width = (g.progress || 0) + "%";
  $("sequence").hidden = !g.sequence || g.level === 1 || !["try","demo"].includes(g.phase);
  $("sequence").textContent = (g.sequence || []).map((t,i) => i+1 === g.step ? "【"+t+"】" : t).join(" → ");
  $("feedback").hidden = !active && g.phase !== "finish";
  const detail = g.phase === "reconnect" ? "暂停输出 · 第 "+g.retry+" 次重连" :
    g.mode === "mirror" && g.active && !g.simulation ?
      (armText || "持续跟随已开启") + "  ·  已更新 "+(g.commands||0)+" 次" :
    g.phase === "finish" ? g.scores.join("  ·  ")+" 分" :
    (g.simulation ? "模拟模式" : "已发送 "+(g.commands||0)+" 组指令") +
    (g.verified ? "  ·  已回读 "+g.verified+" 个关节" : "") + (g.source ? "  ·  "+g.source : "");
  $("feedback").textContent = g.phase === "gait" && g.action_group ?
    (g.simulation ? "模拟预览" : "原厂动作组")+" · "+g.action_group+".d6a" : detail;
  drawMotion(g);
  if (active && g.mode === "mirror" && !g.simulation && !pollError) {
    if (g.phase === "reconnect") {
      $("connection").textContent = "正在重连";
      $("connection").className = "chip";
    } else if (g.phase !== "init") {
      $("connection").textContent = "小熙已连接";
      $("connection").className = "chip ok";
    }
  }
  if (g.mode === "manual") $("testResult").textContent = g.title+" · "+g.hint;
  if (idle) $("testResult").textContent = "";
  notice(message || pollError || problem || (active && (g.warning || g.gait_note)) || (!active && health.servo_error) || (health.mock_servo && !health.voice_test ? "模拟模式，未连接真机" : ""));
  if (g.phase && owner && !speech) speakPhase(g);
}
for (const button of modes) button.onclick = () => {
  if (running || starting) return;
  mode = button.dataset.mode;
  ignored = true;
  message = "";
  drawPanel();
};
$("walk").onchange = $("head").onchange = $("turnSteps").onchange = $("backSteps").onchange = drawPanel;
async function start(action) {
  if (starting || running || demo) return;
  message = "";
  starting = true;
  speechKey = "";
  silence();
  if (sound && !action && !speech) gameVoice.unlock();
  drawPanel();
  try {
    const result = await request("game/start",{mode:action ? "manual" : mode,action,
      head:$("head").checked,walk:mode === "mirror" && $("walk").checked,
      turn_steps:Number($("turnSteps").value),back_steps:Number($("backSteps").value),
      level:Number($("level").value),ai:$("ai").checked && !$("ai").disabled});
    owner = result.id;
    ignored = false;
    if (document.hidden) leave();
    else game = {mode:action ? "manual" : mode,active:true,phase:"init",title:"准备中",hint:"正在连接小熙"};
  } catch(err) {
    message = err.message;
  } finally {
    starting = false;
    drawPanel();
  }
}
async function stop() {
  silence();
  const last = owner;
  owner = null;
  try {await request("game/stop",{id:last,tab:voiceTab});}
  catch {message = "连接已断开，已停止发送心跳。请关注机器人当前动作。";drawPanel();}
}
function leave() {
  if (trialEnded || viewOnly) return;
  silence();
  navigator.sendBeacon("/api/game/leave",JSON.stringify({id:owner,tab:voiceTab}));
  owner = null;
}
$("start").onclick = () => start();
$("stop").onclick = $("stopTest").onclick = stop;
for (const button of tests) button.onclick = () => start(button.dataset.action);
window.addEventListener("keydown",e => {
  if (viewOnly || e.key !== "Escape") return;
  if (running) stop();
  else if (demo) openDemo(false);
  else if (speech) resetVoice = true;
});
window.addEventListener("pagehide",leave);
document.addEventListener("visibilitychange",() => {if(document.hidden) leave();});

async function updateHealth() {
  if (trialEnded) return;
  if (!document.hidden) {
    try {
      health = await request("health");
      if (trialEnded) return;
      const el = $("connection");
      if (!(game.active && game.mode === "mirror" && !game.simulation && game.phase !== "init")) {
        el.className = "chip " + (health.voice_test ? "ok" : health.mock_servo ? "" : health.servo_error ? "err" : "ok");
        el.textContent = health.voice_test ? "本机语音试玩" : health.mock_servo ? "模拟模式" : health.servo_error ? "小熙未连接" : "小熙已连接";
      }
      el.title = health.robot_address || "";
      $("cameraName").textContent = health.mock_camera ? "模拟画面" : health.pc_camera ? "电脑摄像头" : "小熙摄像头";
      $("live").style.transform = health.mirrored ? "" : "scaleX(-1)";
    } catch {
      if (trialEnded) return;
      $("connection").textContent = "网页已断开";
      $("connection").className = "chip err";
    }
    drawPanel();
  }
  setTimeout(updateHealth,4500);
}
const video = $("live");
let videoRetry = 0, cameraProblem = "";
function stream() {
  clearTimeout(videoRetry);
  if (viewOnly || document.hidden || cameraProblem || speech?.test) return;
  video.src = "/stream.mjpg?t="+Date.now();
}
function cameraState(error) {
  if (error === cameraProblem) return;
  cameraProblem = error;
  if (!error) return stream();
  clearTimeout(videoRetry);
  video.hidden = true;
  $("waiting").hidden = false;
  video.removeAttribute("src");
}
video.onload = () => {
  if (!cameraProblem) {video.hidden = false; $("waiting").hidden = true;}
};
video.onerror = () => {
  video.hidden = true;
  $("waiting").hidden = false;
  clearTimeout(videoRetry);
  videoRetry = setTimeout(stream,1300);
};
document.addEventListener("visibilitychange",() => {
  clearTimeout(videoRetry);
  if (document.hidden) video.removeAttribute("src"); else stream();
});
const bones = $("skeleton").getContext("2d");
function drawCamera() {
  const selected = demo || (game.active ? game.mode === "mirror" && (game.walk || game.head) :
    mode === "mirror" && ($("walk").checked || $("head").checked));
  const tracking = $("tracking"), people = pose.people, found = people === 1 && (pose.arms || (selected && pose.body));
  tracking.textContent = people > 1 ? "请单人入镜" : !people ? "等你入镜" : found ? "看到你啦" :
    selected ? "请露出双肩" : game.active && game.mode === "mirror" && game.phase === "mirror" ? "部分可见" : "请露出双手";
  tracking.classList.toggle("ok",!!found);
  $("fps").textContent = !cameraProblem && pose.fps ? pose.fps+" 帧/秒" : "";
  $("waitText").textContent = cameraProblem || problem || "摄像头准备中…";
  bones.clearRect(0,0,640,480);
  if (!$("bones").checked || !pose.points || video.hidden) return;
  const p = pose.points;
  const links = [[11,12],[11,13],[13,15],[12,14],[14,16],[11,23],[12,24],[23,24],[23,25],[24,26],[25,27],[26,28]];
  bones.lineCap = "round";
  for (const [i,j] of links) {
    if (!p[i] || !p[j]) continue;
    bones.beginPath();bones.moveTo(p[i][0]*640,p[i][1]*480);bones.lineTo(p[j][0]*640,p[j][1]*480);
    bones.lineWidth=6;bones.strokeStyle="#0c294977";bones.stroke();
    bones.lineWidth=3;bones.strokeStyle=i%2?"#63ffdc":"#ffda66";bones.stroke();
  }
  for (const i of [0,11,12,13,14,15,16,23,24,25,26,27,28]) {
    if (!p[i]) continue;
    bones.beginPath();bones.arc(p[i][0]*640,p[i][1]*480,5,0,2*Math.PI);
    bones.lineWidth=2;bones.strokeStyle="#103955";bones.stroke();bones.fillStyle="#fff";bones.fill();
  }
}
async function poll() {
  if (trialEnded) return;
  if (!document.hidden) {
    const before = owner, version = demoVersion;
    try {
      const preview = demo ? (demoReset ? "reset" : "turn") : undefined;
      const reset = resetVoice;
      const result = await request("game/poll",{id:before,preview,tab:voiceTab,listen,sound,resetVoice:reset},1100);
      if (trialEnded) return;
      if (reset) resetVoice = false;
      if (before === owner && !starting && !document.hidden) {
        game = result.game;
        if (result.voice?.owner && game.active) {
          owner = result.voice.owner;
          $("head").checked = game.head;
          $("walk").checked = game.walk;
          $("level").value = String(game.level);
          $("ai").checked = !!result.voice.settings.ai;
          if (game.walk) {
            $("backSteps").value = String(game.back_steps);
            $("turnSteps").value = String(game.turn_steps);
          }
          message = "";
        }
        problem = result.problem;
        cameraState(result.camera_error || "");
        pose = result.pose;
        pollError = "";
        if (game.active) {
          ignored = false;
          if (game.mode !== "manual") mode = game.mode;
          if (demo) openDemo(false);
        } else if (demo && version === demoVersion && result.turn_preview) {
          demoReset = false;
          drawDemo(result.turn_preview);
        }
        if (!result.voice?.test) drawCamera();
        drawPanel();
        drawTalk(result.voice);
        if (!game.active) owner = null;
      }
    } catch {
      if (trialEnded) return;
      pollError = "本地游戏连接中断，请检查启动窗口";
      cameraState(pollError);
      if (demo) resetDemo();
      pose = {};
      drawCamera();
      drawPanel();
    }
  }
  setTimeout(poll, document.hidden ? 400 : pollError ? (owner ? 120 : 700) : 75);
}

// 小熙的提示图随目标角度变化，使用关节旋转绘制，不代表硬件回读。
const c = $("bot").getContext("2d"), ink="#163861", blue="#2865df", gold="#ffbd40", white="#fefeff";
function rect(x,y,w,h,r,color,outline=true) {
  c.beginPath();c.roundRect(x,y,w,h,r);c.fillStyle=color;c.fill();
  if (outline) {c.strokeStyle=ink;c.lineWidth=3.4;c.stroke();}
}
function oval(x,y,rx,ry,color,outline=true) {
  c.beginPath();c.ellipse(x,y,rx,ry,0,0,Math.PI*2);c.fillStyle=color;c.fill();
  if (outline) {c.strokeStyle=ink;c.lineWidth=3.4;c.stroke();}
}
function line(x,y,x2,y2,w,color) {
  c.beginPath();c.moveTo(x,y);c.lineTo(x2,y2);c.strokeStyle=color;c.lineWidth=w;c.lineCap="round";c.stroke();
}
function arm(side,lift,bend,swing) {
  c.save();
  c.translate(side*42,139);
  const pitch=swing*Math.PI/180;
  const depth=Math.sin(pitch);
  const reach=Math.max(0,depth);
  const angle = lift < 90 ? 9+lift*.9 : 90+(lift-90)*.69;
  c.rotate(-side * angle * Math.PI/180);
  c.save();
  c.scale(1,Math.max(.12,Math.cos(pitch)));
  rect(-11,-6,22,50,11,white);
  c.restore();
  oval(0,0,14,14,blue);
  oval(0,0,6,6,"#9ee7ff",false);
  c.translate(side*9*depth,39*Math.cos(pitch));
  c.rotate(side*bend*Math.PI/180);
  c.save();
  c.scale(1,Math.max(.12,Math.cos(pitch)));
  rect(-12,-5,24,39,11,white);
  oval(0,0,8,8,ink,false);
  rect(-14,18,28,11,5,blue);
  c.restore();
  c.translate(side*9*depth,39*Math.cos(pitch));
  c.scale(1+reach*.46,1+reach*.46);
  c.translate(0,-39);
  rect(-15,27,30,24,11,gold);
  oval(-11,34,6,7,gold);
  line(-4,34,-4,39,2.3,"#d1832f");line(4,34,4,39,2.3,"#d1832f");
  c.restore();
}
let artist = [0,0,0,0,0,0,0,0];
function paint(ms) {
  const t=ms/1000, playing=game.active || (!ignored && game.phase==="done");
  const goal=speech?.pose || (playing && game.pose ? game.pose : [5,4,112,-42-Math.sin(t*3)*11,0,0]);
  artist=artist.map((v,i)=>v+((goal[i]??0)-v)*0.19);
  c.setTransform(2,0,0,2,380,0);
  c.clearRect(-190,0,380,260);
  oval(0,241,96,10,"#269f8844",false);
  for(const side of [-1,1]) {
    c.save(); c.translate(side*23,187+(game.phase === "gait"?Math.min(0,side*Math.sin(t*7)*10):0));
    rect(-13,0,26,41,10,"#87aacf");rect(-16,12,32,33,11,white);
    rect(-19+side*4,32,39,21,9,blue);
    rect(-11+side*4,35,21,4,2,"#92d3ff",false);
    c.restore();
  }
  c.translate(0, playing ? 0 : 2*Math.sin(t*2.5));
  arm(-1,artist[0],artist[1],artist[6]);
  arm(1,artist[2],artist[3],artist[7]);
  rect(-41,114,82,80,25,white);
  rect(-32,123,64,49,16,blue,false);
  rect(-22,175,44,8,4,"#94b6dc",false);
  c.save();c.translate(0,149);
  c.beginPath();
  for (let i=0;i<10;i++) {
    const a = -Math.PI/2+i*Math.PI/5, r=i%2?8:16;
    c.lineTo(Math.cos(a)*r,Math.sin(a)*r);
  }
  c.closePath();c.fillStyle=gold;c.fill();c.restore();
  c.save();
  c.translate(artist[4]*9,artist[5]*5);
  c.rotate(playing ? 0 : -0.045);
  line(0,17,0,42,5,ink);oval(0,15,9,9,gold);
  rect(-72,58,144,38,14,gold);
  rect(-60,30,120,91,32,white);
  c.translate(artist[4]*9,artist[5]*9);
  rect(-49,46,98,60,24,ink,false);
  for (const side of [-1,1]) {
    oval(side*22,74,6, t%4.2<0.14 ? 1.8:11,"#6cf9e5",false);
    oval(side*34,88,6,3,"#ffa1a1",false);
  }
  c.beginPath();c.moveTo(-7,85);c.quadraticCurveTo(0,94,7,85);c.strokeStyle=white;c.lineWidth=3;c.stroke();
  c.restore();
  requestAnimationFrame(paint);
}
if (!viewOnly) {
  if (new URLSearchParams(location.search).get("demo")==="turn") openDemo(true);
  drawPanel();poll();updateHealth();
  request("local").then(info => {if (!info.voice_test) stream();}).catch(stream);
}
requestAnimationFrame(paint);
