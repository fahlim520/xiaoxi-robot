/* 小熙 · 动作模仿 —— 页面逻辑 */
(function () {
  "use strict";

  var $ = function (id) { return document.getElementById(id); };

  var btnShot = $("btn-shot");
  var btnStand = $("btn-stand");
  var shotLabel = $("btn-shot-label");
  var statusBox = $("status");
  var resultBox = $("result");
  var shotImg = $("shot");
  var shotBox = shotImg.parentElement;
  shotImg.addEventListener("error", function () { shotBox.hidden = true; });
  var nameEl = $("action-name");
  var descEl = $("action-desc");
  var servoList = $("servo-list");
  var metaEl = $("meta");
  var modelEl = $("model-info");
  var mockEl = $("mock-info");
  var liveImg = $("live");
  var delayHint = $("delay-hint");
  var presetGrid = $("preset-grid");

  var busy = false;
  var captureDelay = 2000;
  var presetsRendered = false;
  var countdownTimer = null;

  // ------------------------------------------------------------
  function setStatus(text, cls) {
    statusBox.textContent = text;
    statusBox.className = "status" + (cls ? " " + cls : "");
  }

  function setBusy(value) {
    busy = value;
    if (!value) { clearInterval(countdownTimer); }
    btnShot.disabled = value;
    btnStand.disabled = value;
    shotLabel.textContent = value ? "正在进行…" : "捕捉并模仿";
    var buttons = presetGrid.querySelectorAll("button");
    for (var i = 0; i < buttons.length; i++) {
      buttons[i].disabled = value;
    }
  }

  // 倒计时只是给用户看的，真正等服务端到点才截图
  function countdown(seconds) {
    var left = Math.max(0, Math.round(seconds));
    if (left === 0) {
      setStatus("模型分析中…", "busy");
      return;
    }
    countdownTimer = setInterval(function () {
      if (left <= 1) {
        clearInterval(countdownTimer);
        setStatus("已拍照，模型分析中…", "busy");
        return;
      }
      left -= 1;
      setStatus("站好，还有 " + left + " 秒…", "busy");
    }, 1000);
    setStatus("站好，还有 " + left + " 秒…", "busy");
  }

  // ------------------------------------------------------------
  function renderJoints(joints) {
    var groups = { arm: [], head: [], leg: [] };
    joints.forEach(function (j) {
      (groups[j.kind] || (groups[j.kind] = [])).push(j);
    });

    var html = "";
    ["arm", "head", "leg"].forEach(function (kind) {
      (groups[kind] || []).forEach(function (j) {
        var cls = "servo-row" + (j.enabled ? "" : " disabled");
        var delta = j.delta;
        var deltaText = delta === 0 ? "0" : (delta > 0 ? "+" + delta : "" + delta);
        var deltaCls = "delta" + (delta === 0 ? " zero" : "");
        var degText = (typeof j.deg === "number") ? " " + (j.deg > 0 ? "+" : "") + j.deg + "°" : "";
        html += '<div class="' + cls + '">' +
          '<span class="sid">' + j.id + "</span>" +
          "<span>" + j.role + degText + "</span>" +
          '<span class="' + deltaCls + '">' + j.neutral + " → " + j.target +
          " (" + deltaText + ")</span>" +
          "</div>";
      });
    });
    servoList.innerHTML = html;
  }

  function showResult(data) {
    shotBox.hidden = !data.snapshot;
    if (data.snapshot) {
      shotImg.src = data.snapshot + "?t=" + Date.now();
    }
    nameEl.textContent = data.action_name || "—";
    var desc = data.description || "";
    if (typeof data.confidence === "number") {
      desc += "（置信度 " + Math.round(data.confidence * 100) + "%）";
    }
    descEl.textContent = desc;
    renderJoints(data.joints || []);
    resultBox.classList.remove("hidden");
  }

  // ------------------------------------------------------------
  function imitate() {
    if (busy) { return; }
    setBusy(true);
    countdown(captureDelay / 1000);

    fetch("/api/imitate", { method: "POST" })
      .then(function (resp) {
        return resp.json().then(function (body) { return { code: resp.status, body: body }; });
      })
      .then(function (res) {
        clearInterval(countdownTimer);
        var data = res.body || {};
        if (!data.ok) {
          var err = new Error(data.error || ("请求失败（" + res.code + "）"));
          err.data = data;
          throw err;
        }
        showResult(data);
        setStatus((data.mock_servo ? "模拟完成：" : "已发送模仿指令：") + data.action_name + "，共 " + data.elapsed + "s", "ok");
      })
      .catch(function (err) {
        var extra = err.data || {};
        // 失败也把当时截到的画面显示出来，方便判断是没人、太远还是别的问题
        if (extra.snapshot) {
          shotBox.hidden = false;
          shotImg.src = extra.snapshot + "?t=" + Date.now();
          nameEl.textContent = "没模仿成";
          descEl.textContent = extra.error || "";
          servoList.innerHTML = "";
          resultBox.classList.remove("hidden");
        }
        setStatus("失败：" + err.message, "bad");
      })
      .then(function () {
        setBusy(false);
      });
  }

  function stand() {
    if (busy) { return; }
    setBusy(true);
    setStatus("正在回站立位…", "busy");
    fetch("/api/stand", { method: "POST" })
      .then(function (resp) { return resp.json(); })
      .then(function (data) {
        if (!data.ok) { throw new Error(data.error || "回位失败"); }
        if (data.mock_servo) {
          setStatus("模拟回位完成", "ok");
        } else if (data.arms_verified) {
          setStatus("已发送站立指令，双臂舵机位置已核对", "ok");
        } else {
          setStatus("已发送站立指令，核对了 " + (data.checked_arms || 0) + " 个肩肘舵机", "ok");
        }
      })
      .catch(function (err) {
        setStatus("失败：" + err.message, "bad");
      })
      .then(function () { setBusy(false); });
  }

  // ------------------------------------------------------------
  function runPreset(name, label) {
    if (busy) { return; }
    setBusy(true);
    setStatus("执行预设：" + label, "busy");
    fetch("/api/preset?name=" + encodeURIComponent(name), { method: "POST" })
      .then(function (resp) {
        return resp.json().then(function (body) { return { code: resp.status, body: body }; });
      })
      .then(function (res) {
        var data = res.body || {};
        if (!data.ok) { throw new Error(data.error || ("失败（" + res.code + "）")); }
        showResult(data);
        setStatus((data.mock_servo ? "模拟完成：" : "已发送动作指令：") + data.action_name + "，用时 " + data.elapsed + "s", "ok");
      })
      .catch(function (err) {
        setStatus("失败：" + err.message, "bad");
      })
      .then(function () { setBusy(false); });
  }

  function renderPresets(list) {
    if (!list || !list.length) { return; }
    presetGrid.innerHTML = "";
    list.forEach(function (p) {
      var b = document.createElement("button");
      b.className = "btn preset-btn";
      b.textContent = p.label;
      b.disabled = busy;
      b.addEventListener("click", function () { runPreset(p.name, p.label); });
      presetGrid.appendChild(b);
    });
  }

  // ------------------------------------------------------------
  function loadHealth() {
    fetch("/api/health")
      .then(function (r) { return r.json(); })
      .then(function (data) {
        metaEl.textContent = "运行 " + Math.round(data.uptime) + "s";
        modelEl.textContent = "model: " + data.model;
        if (typeof data.capture_delay_ms === "number") {
          captureDelay = data.capture_delay_ms;
        }
        if (captureDelay > 0) {
          delayHint.textContent = "点按钮后有 " + (captureDelay / 1000) + " 秒时间摆动作。";
        } else {
          delayHint.textContent = "点按钮后立刻拍照。";
        }
        var notes = [];
        if (data.robot_address) { notes.push("真机 " + data.robot_address); }
        if (data.mock_camera) { notes.push("假画面"); }
        if (data.servo_error) { notes.push(data.servo_error); }
        else if (data.mock_servo) { notes.push("舵机模拟模式"); }
        if (data.camera_error) { notes.push(data.camera_error); }
        if (data.model_configured === false) { notes.push("模仿需要配置 API Key"); }
        if (!data.legs_enabled) { notes.push("腿部锁定"); }
        if (data.head_mode === "none") { notes.push("头部锁定"); }
        mockEl.textContent = notes.join(" · ");

        if (!presetsRendered && data.presets && data.presets.length) {
          renderPresets(data.presets);
          presetsRendered = true;
        }
      })
      .catch(function () {
        metaEl.textContent = "连不上服务";
      });
  }

  // 视频流断了自动重连；如果 4 秒还没出画面，就改用静态图片轮询兜底
  var livePolling = null;

  function startPolling() {
    if (livePolling) { return; }
    livePolling = setInterval(function () {
      liveImg.src = "/snapshot.jpg?t=" + Date.now();
    }, 250);
  }

  liveImg.addEventListener("error", function () {
    if (livePolling) { return; }
    setTimeout(function () {
      liveImg.src = "/stream.mjpg?t=" + Date.now();
    }, 1200);
  });

  setTimeout(function () {
    if (!liveImg.naturalWidth) { startPolling(); }
  }, 4000);

  btnShot.addEventListener("click", imitate);
  btnStand.addEventListener("click", stand);

  loadHealth();
  setInterval(loadHealth, 15000);
})();
