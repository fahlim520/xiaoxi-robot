"use strict";

// 与原游戏页面共用 drawCamera、drawPanel、drawTalk 和机器人动画。
(function watchRobot() {
  if (!viewOnly) return;
  document.title = "小熙实时画面 · 动作乐园";
  $("cameraName").textContent = "小熙摄像头";
  $("mic").onclick = null;
  $("mic").setAttribute("aria-label", "机器人麦克风状态");
  $("mic").tabIndex = -1;
  $("cameraName").insertAdjacentHTML("afterend",
    '<label class="tick"><input type="checkbox" id="mirrorView" checked>镜像</label>');
  document.querySelector(".caption").insertAdjacentHTML("beforeend",
    '<button id="expand" type="button" title="全屏查看摄像头" aria-label="全屏查看摄像头">'+
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 4H4v5M15 4h5v5M4 15v5h5M20 15v5h-5"/></svg></button>');
  $("footnote").textContent = "机身版实时画面 · 关闭网页不影响小熙继续游戏";
  document.querySelector("#tips b").textContent = "动作识别";
  document.querySelector("nav").setAttribute("aria-label","机身游戏状态");
  modes.forEach(button => { button.onclick = null; button.disabled = true; });
  const screen = document.querySelector(".screen");
  $("expand").hidden = !document.fullscreenEnabled;
  $("expand").onclick = () => screen.requestFullscreen().catch(()=>{});
  const canvas = video.getContext("2d", {alpha:false});
  const decoder = new TextDecoder();
  let serial = 0, lastStamp = null, timer = 0, pending = null, count = 0, rate = 0;
  let lastRate = performance.now();

  function orient() {
    const mirror = $("mirrorView").checked;
    // 小熙传回的 JPEG 是原图，关键点已经做过左右镜像。
    video.style.transform = mirror ? "scaleX(-1)" : "";
    $("skeleton").style.transform = mirror ? "" : "scaleX(-1)";
  }
  $("mirrorView").onchange = orient;
  $("bones").onchange = drawCamera;
  orient();

  function measurements() {
    const n = pose.people;
    if (!Number.isInteger(n)) return "正在等待机身识别结果";
    if (!n) return "还没有人入镜。请面向小熙，让它看到双肩和双手。";
    if (n > 1) return "有 "+n+" 人入镜，请一次只让一位小朋友站在画面里。";
    const arm = i => {
      const pair = pose.arms ? pose.arms.slice(2*i,2*i+2) : pose.arm_parts?.[i];
      if (!pair) return "未看清";
      const swing = pose.swing?.[i] || 0;
      const position = Math.abs(swing)>Math.max(pair[0],15) ?
        (swing>0 ? "前伸 " : "后摆 ")+Math.round(Math.abs(swing)) : "侧举 "+Math.round(pair[0]);
      return position+"°";
    };
    const yaw = game.active && game.head ? game.head_angle : null;
    const angle = yaw == null ? (pose.face ? "已看到脸" : "未看清脸") :
      (yaw===0 ? "正面" : (yaw<0?"向左 ":"向右 ")+Math.abs(yaw)+"°");
    return "入镜 1 人　·　左臂"+arm(0)+"　·　右臂"+arm(1)+"　·　"+angle;
  }

  function present(meta, bitmap) {
    game = meta.game;
    pose = meta.pose;
    const talk = meta.voice;
    const selected = game.active || talk.stage==="again" ? game.mode : talk.mode;
    mode = selected || "mirror";
    if (!game.active && game.phase!=="finish" && game.phase!=="error") game = {};
    if (!game.active && game.phase==="finish" && talk.stage!=="again") game = {};
    health = {servo_error:meta.control_error, pc_camera:false, mock_servo:false};
    problem = meta.problem;
    cameraProblem = bitmap ? "" : (meta.problem || "正在等待小熙摄像头…");
    if (bitmap) {
      canvas.drawImage(bitmap,0,0,640,480);
      bitmap.close();
      if (lastStamp !== pose.time || !pose.time) count++;
      lastStamp = pose.time;
      const now = performance.now();
      if (now-lastRate >= 1000) {
        rate = Math.round(count*1000/(now-lastRate));
        lastRate = now;
        count = 0;
      }
    }
    video.hidden = !bitmap;
    $("waiting").hidden = !!bitmap;
    drawCamera();
    if (bitmap) $("fps").textContent = rate ? rate+" 帧/秒" : "实时";
    $("fps").title = "机身姿态识别 "+(pose.fps || 0)+" 帧/秒";
    drawPanel();
    // 原页面用 test 切换试玩布局。必须显式传 false，避免每帧切换并隐藏摄像头。
    drawTalk({...talk, test:false});
    $("mic").disabled = true;
    $("mic").title = "机器人麦克风";
    if (!talk.ready && !talk.error) $("sayExample").textContent = "正在小熙上加载中文语音识别";
    if (talk.stage==="sleep" && talk.ready && !talk.speaking && !talk.error) {
      $("reply").textContent = "对小熙说「你好，小熙」";
      $("sayExample").textContent = "机身麦克风收音，小熙会用自己的喇叭回答。";
    }
    if (talk.stage==="choose" && !meta.cloud)
      $("sayExample").textContent = "聊天授权已到期。双击「小熙机身版」可续期，两个游戏仍可继续。";
    if (talk.reply?.includes("电脑摄像头"))
      $("reply").textContent = talk.reply.replace("电脑摄像头","小熙的摄像头");
    for (const item of modes) {
      const on = item.dataset.mode === selected;
      item.disabled = true;
      item.classList.toggle("chosen", on);
      item.setAttribute("aria-pressed",String(on));
    }
    if (!game.phase) {
      $("round").textContent = talk.stage==="chat" ? "聊聊天" : "小熙";
      $("title").textContent = talk.stage==="chat" ? "正在和小熙聊天" :
        selected==="copy" ? "看小熙示范，跟着做" : selected==="mirror" ? "你来做，我来学！" : "一起玩吧！";
      $("hint").textContent = talk.stage==="chat" ? "说「换个游戏」回到游戏选择" :
        selected ? "跟着小熙的语音提示准备" : "对机器人说「魔法镜子」或「跟我学」";
    }
    $("how").textContent = measurements();
    $("connection").textContent = meta.control_error ? "控制未连接" : "小熙已连接";
    $("connection").className = "chip "+(meta.control_error ? "err" : "ok");
  }

  function offline(text) {
    video.hidden = true;
    canvas.clearRect(0,0,640,480);
    $("waiting").hidden = false;
    cameraProblem = text;
    count = rate = 0;
    lastRate = performance.now();
    game = {}; pose = {}; speech = null; health = {}; problem = "";
    scene = "";
    drawPanel();
    drawCamera();
    $("connection").textContent = "等待画面";
    $("connection").className = "chip";
    $("talk").hidden = true;
    $("title").textContent = "小熙实时画面";
    $("hint").textContent = "请让小熙和电脑连接同一网络。";
    $("how").textContent = "等待机身画面";
    modes.forEach(item=>{item.disabled = true; item.classList.remove("chosen");});
  }

  async function receive() {
    if (document.hidden || pending) return;
    const ctrl = new AbortController();
    pending = ctrl;
    const timeout = setTimeout(()=>ctrl.abort(),3000);
    let delay = 0;
    try {
      const resp = await fetch("/frame",{cache:"no-store",signal:ctrl.signal,
        headers:{"X-Xiaoxi-View":"1","X-Frame-Number":String(serial)}});
      serial = Number(resp.headers.get("X-Frame-Number")) || 0;
      if (!resp.ok) {
        offline(resp.status===503 ? await resp.text() : "预览暂时不可用");
        delay = 450;
        return;
      }
      const packet = await resp.arrayBuffer();
      const view = new DataView(packet);
      const n = view.getUint32(0), size = view.getUint32(4);
      if (8+n+size !== packet.byteLength) throw new Error("不完整的画面");
      const meta = JSON.parse(decoder.decode(new Uint8Array(packet,8,n)));
      const bitmap = size ? await createImageBitmap(new Blob([new Uint8Array(packet,8+n,size)],{type:"image/jpeg"})) : null;
      if (ctrl.signal.aborted || document.hidden) { bitmap?.close(); return; }
      present(meta,bitmap);
    } catch {
      if (!document.hidden) offline("画面已断开，正在重连。也可以双击「小熙实时画面」重新打开。");
      delay = 800;
    } finally {
      clearTimeout(timeout);
      pending = null;
      if (!document.hidden) timer = setTimeout(receive,delay);
    }
  }
  function visibility() {
    clearTimeout(timer);
    if (document.hidden) {
      pending?.abort();
      offline("正在恢复机身画面…");
    } else receive();
  }
  document.addEventListener("visibilitychange",visibility);
  window.addEventListener("pageshow",visibility);
  offline("正在连接小熙摄像头…");
  receive();
})();
