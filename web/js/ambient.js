// web/js/ambient.js —— 轻量化纯前端 Web Audio 旅途白噪音合成器（零外链大音频依赖）

(function () {
  const LW = (window.LW = window.LW || {});
  const TRACKS = {
    flight: { label: "客舱巡航", cutoff: 260, q: 0.7, humFreq: 92, humGain: 0.045, chime: "none" },
    hsr: { label: "高铁铁轨", cutoff: 420, q: 0.9, humFreq: 64, humGain: 0.025, chime: "rail" },
    highway: { label: "雨夜高速", cutoff: 340, q: 0.8, humFreq: 78, humGain: 0.03, chime: "rain" },
    rain: { label: "林间细雨", cutoff: 1450, q: 0.5, humFreq: 0, humGain: 0, chime: "rain" },
  };

  let ctx = null;
  let masterGain = null;
  let filterNode = null;
  let humOsc = null;
  let humGain = null;
  let noiseSource = null;
  let railTimer = null;
  let playing = false;
  let currentTrack = "flight";
  let volume = 0.35;

  try {
    const savedTrack = localStorage.getItem("lw_ambient_track");
    if (savedTrack && TRACKS[savedTrack]) currentTrack = savedTrack;
    const savedVol = Number(localStorage.getItem("lw_ambient_vol"));
    if (!Number.isNaN(savedVol) && savedVol >= 0 && savedVol <= 1) volume = savedVol;
  } catch {}

  function createNoiseBuffer(audioCtx) {
    const len = audioCtx.sampleRate * 3;
    const buf = audioCtx.createBuffer(1, len, audioCtx.sampleRate);
    const data = buf.getChannelData(0);
    // 柔顺粉红噪音滤波近似（避免刺耳白噪高频）
    let b0 = 0, b1 = 0, b2 = 0;
    for (let i = 0; i < len; i++) {
      const white = Math.random() * 2 - 1;
      b0 = 0.997 * b0 + white * 0.029;
      b1 = 0.985 * b1 + white * 0.032;
      b2 = 0.950 * b2 + white * 0.048;
      data[i] = (b0 + b1 + b2 + white * 0.015) * 0.7;
    }
    return buf;
  }

  function triggerRailClack() {
    if (!playing || !ctx || !masterGain || currentTrack !== "hsr") return;
    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const g = ctx.createGain();
    osc.type = "triangle";
    osc.frequency.setValueAtTime(118, now);
    osc.frequency.exponentialRampToValueAtTime(52, now + 0.08);
    g.gain.setValueAtTime(0.05, now);
    g.gain.exponentialRampToValueAtTime(0.0001, now + 0.09);
    osc.connect(g);
    g.connect(masterGain);
    osc.start(now);
    osc.stop(now + 0.1);
  }

  function applyTrackParams() {
    const t = TRACKS[currentTrack] || TRACKS.flight;
    if (filterNode && ctx) {
      filterNode.frequency.setTargetAtTime(t.cutoff, ctx.currentTime, 0.2);
      filterNode.Q.setTargetAtTime(t.q, ctx.currentTime, 0.2);
    }
    if (humOsc && humGain && ctx) {
      if (t.humFreq > 0) {
        humOsc.frequency.setTargetAtTime(t.humFreq, ctx.currentTime, 0.2);
        humGain.gain.setTargetAtTime(t.humGain, ctx.currentTime, 0.2);
      } else {
        humGain.gain.setTargetAtTime(0.0, ctx.currentTime, 0.15);
      }
    }
  }

  function start() {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return false;
    if (!ctx) {
      ctx = new AudioCtx();
      masterGain = ctx.createGain();
      masterGain.gain.value = volume * 0.45;
      masterGain.connect(ctx.destination);

      filterNode = ctx.createBiquadFilter();
      filterNode.type = "lowpass";
      filterNode.connect(masterGain);

      humOsc = ctx.createOscillator();
      humOsc.type = "sine";
      humGain = ctx.createGain();
      humOsc.connect(humGain);
      humGain.connect(masterGain);
      humOsc.start();
    }
    if (ctx.state === "suspended") ctx.resume().catch(() => {});
    if (!noiseSource) {
      noiseSource = ctx.createBufferSource();
      noiseSource.buffer = createNoiseBuffer(ctx);
      noiseSource.loop = true;
      noiseSource.connect(filterNode);
      noiseSource.start();
    }
    playing = true;
    applyTrackParams();
    if (!railTimer) {
      railTimer = setInterval(triggerRailClack, 1150);
    }
    syncUi();
    return true;
  }

  function stop() {
    playing = false;
    if (railTimer) {
      clearInterval(railTimer);
      railTimer = null;
    }
    if (noiseSource) {
      try { noiseSource.stop(); } catch {}
      noiseSource.disconnect();
      noiseSource = null;
    }
    if (masterGain && ctx) {
      masterGain.gain.setTargetAtTime(0, ctx.currentTime, 0.08);
      setTimeout(() => {
        if (!playing && masterGain) masterGain.gain.value = volume * 0.45;
      }, 150);
    }
    syncUi();
  }

  function toggle() {
    if (playing) stop();
    else start();
    return playing;
  }

  function setTrack(track) {
    if (!TRACKS[track]) return;
    currentTrack = track;
    try { localStorage.setItem("lw_ambient_track", track); } catch {}
    applyTrackParams();
    syncUi();
  }

  function setVolume(vol) {
    volume = Math.max(0, Math.min(1, Number(vol)));
    try { localStorage.setItem("lw_ambient_vol", String(volume)); } catch {}
    if (masterGain && ctx && playing) {
      masterGain.gain.setTargetAtTime(volume * 0.45, ctx.currentTime, 0.05);
    }
    syncUi();
  }

  function syncWithVehicle(vt) {
    if (TRACKS[vt] && !playing) {
      currentTrack = vt;
      const sel = document.getElementById("ambientTrackSelect");
      if (sel) sel.value = vt;
    }
  }

  function syncUi() {
    const btn = document.getElementById("ambientToggleBtn");
    const topBtn = document.getElementById("btnAmbientTop");
    const sel = document.getElementById("ambientTrackSelect");
    const vol = document.getElementById("ambientVolumeSlider");
    if (btn) {
      btn.innerHTML = `${LW.icon(playing ? "volumeOn" : "volumeOff", "sm")}<span class="btn-label">${playing ? "白噪音开" : "白噪音关"}</span>`;
      btn.classList.toggle("primary", playing);
      btn.classList.toggle("secondary", !playing);
    }
    if (topBtn) {
      topBtn.classList.toggle("is-active", playing);
      const trackLabel = TRACKS[currentTrack]?.label || "氛围音";
      topBtn.innerHTML = `${LW.icon(playing ? "volumeOn" : "volumeOff")}<span class="btn-label">${playing ? `${trackLabel} · 开` : "氛围音"}</span>`;
    }
    if (sel && sel.value !== currentTrack) sel.value = currentTrack;
    if (vol && Math.abs(Number(vol.value) - Math.round(volume * 100)) > 1) {
      vol.value = String(Math.round(volume * 100));
    }
  }

  function bindAmbient() {
    document.getElementById("ambientToggleBtn")?.addEventListener("click", toggle);
    document.getElementById("btnAmbientTop")?.addEventListener("click", toggle);
    document.getElementById("ambientTrackSelect")?.addEventListener("change", (e) => setTrack(e.target.value));
    document.getElementById("ambientVolumeSlider")?.addEventListener("input", (e) => setVolume(Number(e.target.value) / 100));
    syncUi();
  }

  LW.ambient = { toggle, start, stop, setTrack, setVolume, syncWithVehicle, bindAmbient, isPlaying: () => playing };
})();
