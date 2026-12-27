/* KI.AI Production Upgrade Frontend Module */
(function () {
  'use strict';

  var csrfToken = '';
  var msgPollTimer = null;
  var activeConversationId = null;
  var activeKikiConvId = null;
  var kikiAbortController = null;
  var lastUserPrompt = '';
  var kikiLanguage = localStorage.getItem('ki_kiki_lang') || 'en';
  var lightingCanvas = null;
  var lastLightCheck = 0;

  function esc(str) {
    return String(str == null ? '' : str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  /* XSS-safe lightweight Markdown formatter for Kiki replies */
  function renderMarkdown(raw) {
    var safe = esc(raw || '');
    safe = safe.replace(/`([^`]+)`/g, '<code>$1</code>');
    safe = safe.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    safe = safe.replace(/\*([^*]+)\*/g, '<em>$1</em>');
    var lines = safe.split(/\r?\n/);
    var out = [];
    var inList = false;
    for (var i = 0; i < lines.length; i++) {
      var line = lines[i].trim();
      if (/^[-*•]\s+/.test(line)) {
        if (!inList) { out.push('<ul>'); inList = true; }
        out.push('<li>' + line.replace(/^[-*•]\s+/, '') + '</li>');
      } else {
        if (inList) { out.push('</ul>'); inList = false; }
        if (/^###?\s+/.test(line)) {
          out.push('<p><strong>' + line.replace(/^###?\s+/, '') + '</strong></p>');
        } else if (line) {
          out.push('<p>' + line + '</p>');
        }
      }
    }
    if (inList) out.push('</ul>');
    return '<div class="kiki-md">' + out.join('') + '</div>';
  }

  /* CSRF bootstrap + global fetch wrapper for X-CSRF-Token */
  var csrfInflight = null;
  async function ensureCsrf() {
    if (csrfToken) return csrfToken;
    if (csrfInflight) return csrfInflight;
    csrfInflight = (async function () {
      try {
        var r = await origFetch('/api/auth/csrf', { credentials: 'same-origin' });
        var d = await r.json();
        if (d && d.csrf_token) csrfToken = d.csrf_token;
      } catch (e) {}
      csrfInflight = null;
      return csrfToken;
    })();
    return csrfInflight;
  }

  window.ensureCsrfReady = ensureCsrf;

  window.updateCsrfToken = function (tok) {
    csrfToken = tok || '';
  };

  window.refreshCsrfToken = async function () {
    csrfToken = '';
    return await ensureCsrf();
  };

  var origFetch = window.fetch;
  window.fetch = async function (input, init) {
    init = init || {};
    var method = (init.method || 'GET').toUpperCase();
    var urlStr = typeof input === 'string' ? input : (input && input.url ? input.url : '');
    if (method !== 'GET' && method !== 'HEAD' && urlStr.indexOf('/api/auth/csrf') === -1) {
      if (!csrfToken) await ensureCsrf();
      if (csrfToken) {
        if (init.headers instanceof Headers) {
          if (!init.headers.has('X-CSRF-Token')) init.headers.set('X-CSRF-Token', csrfToken);
        } else {
          init.headers = Object.assign({ 'X-CSRF-Token': csrfToken }, init.headers || {});
        }
      }
    }
    return origFetch.call(window, input, init);
  };

  /* Theme Toggle (Dark / Light) */
  function applyTheme(theme) {
    var t = theme === 'light' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', t);
    localStorage.setItem('ki_theme', t);
    var btn = document.getElementById('btn-theme-toggle');
    if (btn) btn.innerHTML = (typeof window.kiIcon === 'function') ? window.kiIcon(t === 'light' ? 'moon' : 'sun', 16) : (t === 'light' ? 'Dark' : 'Light');
  }

  window.toggleAppTheme = function () {
    var cur = document.documentElement.getAttribute('data-theme') || 'dark';
    applyTheme(cur === 'dark' ? 'light' : 'dark');
  };

  /* Local client-side camera brightness check (never uploads images) */
  window.sampleCameraLighting = function (videoEl) {
    var now = Date.now();
    if (now - lastLightCheck < 2200 || !videoEl || !videoEl.videoWidth) return '';
    lastLightCheck = now;
    try {
      if (!lightingCanvas) {
        lightingCanvas = document.createElement('canvas');
        lightingCanvas.width = 48;
        lightingCanvas.height = 36;
      }
      var ctx = lightingCanvas.getContext('2d', { willReadFrequently: true });
      ctx.drawImage(videoEl, 0, 0, 48, 36);
      var data = ctx.getImageData(0, 0, 48, 36).data;
      var sum = 0;
      for (var i = 0; i < data.length; i += 4) {
        sum += (0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2]);
      }
      var avgLuma = sum / (48 * 36);
      if (avgLuma < 42) return 'Room lighting looks low — face a soft light source for sharper tracking.';
      if (avgLuma > 235) return 'Strong backlight detected — avoid bright windows directly behind you.';
      return '';
    } catch (e) {
      return '';
    }
  };

  /* Hook Pose Details Modal enrichment */
  var origOpenPoseDetails = window.openPoseDetails;
  window.openPoseDetails = function (poseId) {
    if (typeof origOpenPoseDetails === 'function') origOpenPoseDetails(poseId);
    var p = (window.allPoses || []).find(function (x) { return Number(x.id) === Number(poseId); });
    var body = document.getElementById('pose-details-body');
    if (!p || !body || body.querySelector('.prod-pose-extra')) return;

    var extra = document.createElement('div');
    extra.className = 'prod-pose-extra';
    extra.style.marginTop = '16px';
    extra.style.paddingTop = '14px';
    extra.style.borderTop = '1px solid var(--border-subtle)';

    var parts = [];
    if (p.target_muscles && p.target_muscles.length) {
      parts.push('<div><strong>Target Muscles:</strong> ' + esc(Array.isArray(p.target_muscles) ? p.target_muscles.join(', ') : p.target_muscles) + '</div>');
    }
    if (p.breathing_instructions) {
      parts.push('<div style="margin-top:6px;"><strong>Breathing Cue:</strong> ' + esc(p.breathing_instructions) + '</div>');
    }
    if (p.common_mistakes && p.common_mistakes.length) {
      parts.push('<div style="margin-top:6px;"><strong>Common Mistakes:</strong> ' + esc(Array.isArray(p.common_mistakes) ? p.common_mistakes.join(' • ') : p.common_mistakes) + '</div>');
    }
    if (p.contraindications) {
      parts.push('<div style="margin-top:6px;color:var(--status-warning);"><strong>Contraindications:</strong> ' + esc(p.contraindications) + '</div>');
    }
    if (p.beginner_modifications) {
      parts.push('<div style="margin-top:6px;"><strong>Beginner Modification:</strong> ' + esc(p.beginner_modifications) + '</div>');
    }
    if (p.advanced_variations) {
      parts.push('<div style="margin-top:6px;"><strong>Advanced Variation:</strong> ' + esc(p.advanced_variations) + '</div>');
    }
    extra.innerHTML = '<div style="font-size:13px;line-height:1.6;color:var(--muted);">' + parts.join('') + '</div>';
    body.appendChild(extra);
  };

  /* =========================================================
     1. CUSTOMER DASHBOARD (Real Database Charts & Goals)
     ========================================================= */
  window.loadProductionDashboard = async function () {
    if (!window.currentUser || !window.currentUser.id) return;
    var uid = window.currentUser.id;
    try {
      var res = await KI.api('/api/dashboard/' + uid);
      var dash = res.dashboard || {};
      var summary = dash.stats || dash.summary || {};

      var kpiEl = document.getElementById('dash-kpi-grid');
      if (kpiEl) {
        var mins = Math.round((summary.total_duration_seconds || 0) / 60);
        kpiEl.innerHTML =
          '<div class="prod-kpi"><div class="prod-kpi-val">' + (dash.streak_days || 0) + 'd</div><div class="prod-kpi-lbl">Practice Streak</div></div>' +
          '<div class="prod-kpi"><div class="prod-kpi-val">' + (summary.total_sessions || 0) + '</div><div class="prod-kpi-lbl">Completed Sessions</div></div>' +
          '<div class="prod-kpi"><div class="prod-kpi-val">' + mins + 'm</div><div class="prod-kpi-lbl">Total Practice Time</div></div>' +
          '<div class="prod-kpi"><div class="prod-kpi-val">' + Math.round(summary.average_accuracy || 0) + '%</div><div class="prod-kpi-lbl">Average Accuracy</div></div>' +
          '<div class="prod-kpi"><div class="prod-kpi-val">' + Math.round(summary.best_score || 0) + '%</div><div class="prod-kpi-lbl">Personal Best</div></div>';
      }

      /* 90-day activity heatmap */
      var hmEl = document.getElementById('dash-heatmap');
      if (hmEl) {
        var activityMap = {};
        (dash.daily_activity || []).forEach(function (d) { activityMap[d.activity_date] = d; });
        var html = [];
        var today = new Date();
        for (var i = 44; i >= 0; i--) {
          var dt = new Date(today.getTime() - i * 86400000);
          var iso = dt.toISOString().slice(0, 10);
          var rec = activityMap[iso];
          var cls = '';
          if (rec && rec.sessions_count >= 3) cls = 'lvl-3';
          else if (rec && rec.sessions_count === 2) cls = 'lvl-2';
          else if (rec && rec.sessions_count === 1) cls = 'lvl-1';
          var title = iso + ': ' + (rec ? (rec.sessions_count + ' session(s), avg ' + Math.round(rec.avg_accuracy || 0) + '%') : 'No session');
          html.push('<div class="heatmap-cell ' + cls + '" title="' + esc(title) + '"></div>');
        }
        hmEl.innerHTML = html.join('');
      }

      /* Frequent mistakes */
      var mkEl = document.getElementById('dash-mistakes-list');
      if (mkEl) {
        var mks = dash.frequent_mistakes || [];
        mkEl.innerHTML = mks.length
          ? mks.map(function (m) {
              return '<div style="display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid var(--border-subtle);font-size:13px;"><span>' + esc(m.joint_name.replace(/_/g, ' ')) + '</span><b>' + m.occurrences + 'x</b></div>';
            }).join('')
          : '<div style="color:var(--muted);font-size:13px;">No recurring joint deviations recorded yet.</div>';
      }

      /* Personal Goals */
      var goalsEl = document.getElementById('dash-goals-list');
      if (goalsEl) {
        var goals = dash.goals || [];
        goalsEl.innerHTML = goals.length
          ? goals.map(function (g) {
              return '<div style="display:flex;justify-content:space-between;align-items:center;padding:8px 0;border-bottom:1px solid var(--border-subtle);font-size:13px;">' +
                '<div><strong>' + esc(g.title) + '</strong><div style="font-size:11.5px;color:var(--muted);">Target: ' + g.target_value + ' ' + esc(g.unit) + ' (' + esc(g.status) + ')</div></div></div>';
            }).join('')
          : '<div style="color:var(--muted);font-size:13px;">Add a personal weekly or accuracy goal below.</div>';
      }

      /* Custom Routines */
      var rtEl = document.getElementById('dash-routines-list');
      if (rtEl) {
        var rts = dash.routines || [];
        rtEl.innerHTML = rts.length
          ? rts.map(function (r) {
              return '<div style="display:flex;justify-content:space-between;align-items:center;padding:10px 0;border-bottom:1px solid var(--border-subtle);font-size:13px;">' +
                '<div><strong>' + esc(r.title) + '</strong><div style="font-size:11.5px;color:var(--muted);">' + esc(r.goal) + ' • ' + esc(r.level) + ' • ' + r.duration_minutes + ' min</div></div>' +
                '<button class="btn btn-secondary" style="min-height:32px;padding:4px 12px;font-size:11.5px;" onclick="launchCustomRoutine(' + r.id + ')">Start</button></div>';
            }).join('')
          : '<div style="color:var(--muted);font-size:13px;">Save an adaptive routine from Programs or create your own below.</div>';
      }
    } catch (e) {}
  };

  window.createPersonalGoal = async function () {
    if (!window.currentUser) return Auth.open();
    var title = (document.getElementById('goal-title-input')?.value || '').trim();
    var target = Number(document.getElementById('goal-target-input')?.value || 5);
    if (!title) return KI.toast('Enter a goal title.', 'error');
    try {
      await KI.api('/api/goals/' + window.currentUser.id, { method: 'POST', body: { title: title, goal_type: 'sessions', target_value: target, unit: 'sessions' } });
      document.getElementById('goal-title-input').value = '';
      KI.toast('Goal saved.', 'success');
      window.loadProductionDashboard();
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  window.saveCustomRoutineQuick = async function () {
    if (!window.currentUser) return Auth.open();
    var title = (document.getElementById('routine-title-input')?.value || '').trim();
    var dur = Number(document.getElementById('routine-duration-input')?.value || 20);
    if (!title) return KI.toast('Enter a routine name.', 'error');
    var exercises = (window.allPoses || []).slice(0, 4).map(function (p) {
      return { pose_id: p.id, name: p.name, duration: 25 };
    });
    try {
      await KI.api('/api/routines', {
        method: 'POST',
        body: { title: title, goal: userPreferences.goal || 'General Fitness', level: userPreferences.level || 'Beginner', duration_minutes: dur, exercises: exercises }
      });
      document.getElementById('routine-title-input').value = '';
      KI.toast('Custom routine saved.', 'success');
      window.loadProductionDashboard();
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  window.launchCustomRoutine = async function (routineId) {
    if (!window.currentUser) return Auth.open();
    try {
      var res = await KI.api('/api/dashboard/' + window.currentUser.id);
      var r = (res.dashboard?.routines || []).find(function (x) { return x.id === routineId; });
      var list = (r && (r.exercises || r.steps)) || [];
      if (!r || !list.length) return;
      window.currentSessionPlan = {
        goal: r.goal, level: r.level, duration_minutes: r.duration_minutes,
        roadmap: list.map(function (s, idx) {
          return { step: idx + 1, target_pose_id: s.pose_id, pose_id: s.pose_id, name: s.name, duration: s.duration || 25, hold_seconds: s.duration || 25 };
        })
      };
      if (typeof showSessionIntroModal === 'function') showSessionIntroModal(window.currentSessionPlan);
      else switchView('session-intro');
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  window.exportCustomerRecords = function (fmt) {
    if (!window.currentUser) return Auth.open();
    window.location.href = '/api/dashboard/' + window.currentUser.id + '/export?format=' + encodeURIComponent(fmt);
  };

  window.deletePersonalPracticeRecords = async function () {
    if (!window.currentUser) return Auth.open();
    if (!confirm('Delete your recorded practice history, daily activity counts, and goals? Your account login remains active.')) return;
    try {
      await KI.api('/api/dashboard/' + window.currentUser.id + '/records', { method: 'DELETE' });
      KI.toast('Practice records deleted.', 'success');
      window.loadProductionDashboard();
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  /* =========================================================
     2. KIKI AI CONVERSATIONAL UPGRADE (SSE + Lang + Memory)
     ========================================================= */
  var kikiAudioCtx = null;
  var kikiGainNode = null;
  var kikiAnalyserNode = null;
  var kikiActiveSource = null;
  var kikiLipRafId = null;
  var kikiCaptionsOn = localStorage.getItem('ki_kiki_cc') !== '0';
  var kikiVolume = Math.max(0, Math.min(1, parseFloat(localStorage.getItem('ki_kiki_vol') || '1') || 1));
  var kikiMuted = false;
  var kikiQuotaExhausted = false;
  var kikiVoiceUnlocked = false;
  var kikiCurrentPage = 'home';
  var kikiGreetedForUser = null;
  var kikiRecentCorrections = [];
  var kikiEventCooldowns = new Map();
  var kikiMicState = { starting: false, recording: false, stream: null, ctx: null, proc: null, sink: null, chunks: [], sampleRate: 16000, autoTimer: null };

  function syncVoiceStatusUI(stateStr) {
    var pill = document.getElementById('hud-voice-pill');
    var waveBox = document.getElementById('audio-wave-box');
    var mBtn = document.getElementById('hud-card-mute-btn');
    var hBtn = document.getElementById('btn-hud-stop-voice');
    var dispState = kikiMuted ? 'MUTED' : (kikiQuotaExhausted ? 'TEXT MODE' : (stateStr || 'IDLE'));
    if (pill) {
      pill.innerText = dispState;
      if (dispState === 'SPEAKING') {
        pill.style.background = 'rgba(232, 90, 157, 0.22)';
        pill.style.color = 'var(--pink-light)';
        if (waveBox) waveBox.style.display = 'inline-flex';
      } else {
        pill.style.background = 'var(--surface-3)';
        pill.style.color = 'var(--text)';
        if (waveBox) waveBox.style.display = 'none';
      }
    }
    if (mBtn) mBtn.innerText = kikiMuted ? 'UNMUTE' : 'MUTE';
    if (hBtn) hBtn.innerText = kikiMuted ? 'UNMUTE' : 'MUTE';
  }

  function showKikiQuotaBanner(show, msg) {
    kikiQuotaExhausted = !!show;
    var bar = document.getElementById('kiki-quota-banner');
    var txt = document.getElementById('kiki-quota-msg');
    if (bar) bar.style.display = show ? 'flex' : 'none';
    if (txt && msg) txt.textContent = msg;
    if (show) syncVoiceStatusUI('TEXT MODE');
  }

  function ensureKikiAudioGraph() {
    var AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    if (!kikiAudioCtx) {
      kikiAudioCtx = new AC();
      kikiAnalyserNode = kikiAudioCtx.createAnalyser();
      kikiAnalyserNode.fftSize = 256;
      kikiAnalyserNode.smoothingTimeConstant = 0.72;
      kikiGainNode = kikiAudioCtx.createGain();
      kikiGainNode.gain.value = kikiMuted ? 0 : kikiVolume;
      kikiAnalyserNode.connect(kikiGainNode);
      kikiGainNode.connect(kikiAudioCtx.destination);
    }
    if (kikiAudioCtx.state === 'suspended') {
      kikiAudioCtx.resume().catch(function () {});
    }
    if (kikiAudioCtx.state === 'running') {
      kikiVoiceUnlocked = true;
      var ub = document.getElementById('kiki-voice-unlock-bar');
      if (ub) ub.style.display = 'none';
    }
    return kikiAudioCtx;
  }

  function updateKikiCaptions(text) {
    var cap = document.getElementById('kiki-live-captions');
    if (!cap) return;
    cap.classList.toggle('captions-hidden', !kikiCaptionsOn);
    if (text) cap.textContent = String(text).replace(/[*#`]/g, '').trim().slice(0, 260);
  }

  window.toggleKikiCaptions = function () {
    kikiCaptionsOn = !kikiCaptionsOn;
    localStorage.setItem('ki_kiki_cc', kikiCaptionsOn ? '1' : '0');
    var btn = document.getElementById('kiki-cc-toggle');
    if (btn) btn.classList.toggle('active', kikiCaptionsOn);
    updateKikiCaptions();
  };

  window.setKikiVolume = function (val) {
    kikiVolume = Math.max(0, Math.min(1, Number(val) || 0));
    localStorage.setItem('ki_kiki_vol', String(kikiVolume));
    if (kikiGainNode && !kikiMuted) kikiGainNode.gain.value = kikiVolume;
  };

  window.stopAllKikiAudio = function () {
    if (kikiLipRafId) {
      cancelAnimationFrame(kikiLipRafId);
      kikiLipRafId = null;
    }
    if (kikiActiveSource) {
      try { kikiActiveSource.onended = null; kikiActiveSource.stop(); } catch (e) {}
      kikiActiveSource = null;
    }
    if (window.Kiki && typeof window.Kiki.setMouthLevel === 'function') {
      window.Kiki.setMouthLevel(0);
    }
    syncVoiceStatusUI(kikiMuted ? 'MUTED' : 'IDLE');
  };

  function collectLivePostureContext() {
    try {
      if (window.Kiki && typeof window.Kiki.getLivePostureContext === 'function') {
        return window.Kiki.getLivePostureContext();
      }
    } catch (e) {}
    return {};
  }

  function startLipSyncMonitor(endState) {
    if (!kikiAnalyserNode || !window.Kiki || typeof window.Kiki.setMouthLevel !== 'function') return;
    var buf = new Uint8Array(kikiAnalyserNode.frequencyBinCount);
    function tick() {
      if (!kikiActiveSource) {
        window.Kiki.setMouthLevel(0);
        return;
      }
      kikiAnalyserNode.getByteTimeDomainData(buf);
      var sum = 0;
      for (var i = 0; i < buf.length; i++) {
        var norm = (buf[i] - 128) / 128;
        sum += norm * norm;
      }
      var rms = Math.sqrt(sum / buf.length);
      var level = Math.max(0, Math.min(1, (rms - 0.015) * 4.5));
      window.Kiki.setMouthLevel(level);
      kikiLipRafId = requestAnimationFrame(tick);
    }
    if (kikiLipRafId) cancelAnimationFrame(kikiLipRafId);
    kikiLipRafId = requestAnimationFrame(tick);
    if (window.Kiki.setState) window.Kiki.setState('speaking');
    window.kikiTargetPostSpeechState = endState || 'idle';
  }

  async function playKikiWavWithLipSync(wavB64, captionText, charState) {
    updateKikiCaptions(captionText);
    var kSpeakBtn = document.getElementById('kiki-speak-toggle');
    var speakActive = !(kSpeakBtn && kSpeakBtn.classList.contains('kiki-off'));
    if (!speakActive || !wavB64) {
      if (window.Kiki && window.Kiki.setState && charState) window.Kiki.setState(charState);
      return false;
    }
    window.stopAllKikiAudio();
    var ctx = ensureKikiAudioGraph();
    if (!ctx) return false;
    try {
      if (ctx.state === 'suspended') await ctx.resume();
      if (ctx.state === 'running') {
        kikiVoiceUnlocked = true;
        var ub = document.getElementById('kiki-voice-unlock-bar');
        if (ub) ub.style.display = 'none';
      }
      var bin = atob(wavB64);
      var bytes = new Uint8Array(bin.length);
      for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      var audioBuf = await ctx.decodeAudioData(bytes.buffer.slice(0));
      var src = ctx.createBufferSource();
      src.buffer = audioBuf;
      src.connect(kikiAnalyserNode);
      kikiActiveSource = src;
      syncVoiceStatusUI('SPEAKING');
      src.onended = function () {
        if (kikiActiveSource === src) kikiActiveSource = null;
        if (kikiLipRafId) { cancelAnimationFrame(kikiLipRafId); kikiLipRafId = null; }
        if (window.Kiki && window.Kiki.setMouthLevel) window.Kiki.setMouthLevel(0);
        syncVoiceStatusUI('IDLE');
        if (window.Kiki && window.Kiki.setState) {
          var nextSt = (charState && charState !== 'speaking') ? charState : 'idle';
          window.Kiki.setState(nextSt);
        }
      };
      startLipSyncMonitor(charState);
      src.start(0);
      return true;
    } catch (e) {
      if (window.Kiki && window.Kiki.setMouthLevel) window.Kiki.setMouthLevel(0);
      syncVoiceStatusUI('IDLE');
      return false;
    }
  }

  function showKikiTextOnlyNotice(text, captionText, charState, isQuota) {
    updateKikiCaptions(captionText || text);
    var hudFb = document.getElementById('hud-feedback');
    if (hudFb && text) hudFb.innerText = String(text).replace(/[*#`]/g, '').trim().slice(0, 200);
    if (isQuota) {
      showKikiQuotaBanner(true, 'Gemini voice quota reached — continuing with grounded text coaching.');
    }
    syncVoiceStatusUI(isQuota ? 'TEXT MODE' : 'IDLE');
    if (window.Kiki && window.Kiki.setState) window.Kiki.setState(charState || 'idle');
  }

  function executeKikiActions(actions) {
    if (!Array.isArray(actions) || !actions.length) return;
    actions.forEach(function (act) {
      if (!act || !act.type) return;
      if (act.requires_confirmation && act.type === 'end_session') {
        var bar = document.getElementById('kiki-confirm-bar');
        if (bar) {
          bar.innerHTML =
            '<span>' + esc(act.confirmation_prompt || 'End current yoga session?') + '</span>' +
            '<div style="display:flex;gap:6px;">' +
              '<button type="button" class="kiki-mini-btn active" onclick="document.getElementById(\'kiki-confirm-bar\').style.display=\'none\';if(typeof completeFullSession===\'function\')completeFullSession();">Confirm</button>' +
              '<button type="button" class="kiki-mini-btn" onclick="document.getElementById(\'kiki-confirm-bar\').style.display=\'none\';">Keep Practicing</button>' +
            '</div>';
          bar.style.display = 'flex';
        }
        return;
      }
      if (act.type === 'navigate' && typeof window.switchView === 'function') {
        window.switchView(act.view);
      } else if (act.type === 'start_today_session') {
        if (typeof window.openPracticeIntro === 'function') window.openPracticeIntro();
      } else if (act.type === 'start_surya_namaskar') {
        var poses = (window.allPoses || []).filter(function (p) { return (p.name || '').toLowerCase().indexOf('surya') !== -1; });
        if (poses.length && typeof window.switchView === 'function') {
          window.currentSessionPlan = {
            title: 'Surya Namaskar — 12-Step Sun Salutation',
            level: 'All Levels',
            focus_area: 'Full Body Mobility & Breath',
            target_duration_minutes: 15,
            roadmap: poses.map(function (p, i) { return { step: i + 1, pose_id: p.id, target_pose_id: p.id, name: p.name, hold_seconds: p.hold_duration || 20, breathing_cue: 'Move smoothly with your breath' }; })
          };
          if (typeof window.openPracticeIntro === 'function') window.openPracticeIntro();
        }
      } else if (act.type === 'filter_poses' && typeof window.switchView === 'function') {
        window.switchView('library');
        var qEl = document.getElementById('library-search-input');
        if (qEl && !act.query) qEl.value = '';
        if (act.difficulty && typeof window.setLibraryDifficulty === 'function') {
          var btn = Array.from(document.querySelectorAll('#view-library .explore-filter-bar .filter-chip')).find(function (b) { return (b.dataset.diff || b.textContent || '').trim().toLowerCase() === act.difficulty.toLowerCase(); });
          window.setLibraryDifficulty(btn || null, act.difficulty);
        }
        if (act.query && typeof window.filterLibrary === 'function') window.filterLibrary(act.query);
      } else if (act.type === 'open_pose' && act.pose_id && typeof window.openPoseDetails === 'function') {
        window.switchView('library');
        window.openPoseDetails(act.pose_id);
      } else if (act.type === 'practice_control') {
        if ((act.command === 'pause' || act.command === 'resume') && typeof window.togglePausePractice === 'function') {
          window.togglePausePractice();
        } else if (act.command === 'skip' && typeof window.skipCurrentExercise === 'function') {
          window.skipCurrentExercise();
        } else if (act.command === 'explain_pose' && typeof window.openPoseDetailsForCurrentStep === 'function') {
          window.openPoseDetailsForCurrentStep();
        }
      } else if (act.type === 'end_session' && act.confirmed && typeof window.completeFullSession === 'function') {
        window.completeFullSession();
      }
    });
  }

  window.KikiSession = {
    recentCorrections: kikiRecentCorrections,
    recordCorrection: function (msg) {
      if (!msg) return;
      if (kikiRecentCorrections[0] !== msg) {
        kikiRecentCorrections.unshift(msg);
        if (kikiRecentCorrections.length > 4) kikiRecentCorrections.pop();
      }
    },
    setCurrentPage: function (pageName) {
      kikiCurrentPage = String(pageName || 'home');
    },
    setPoseContext: function (poseId) {
      if (window.Kiki && window.Kiki.setPoseContext) window.Kiki.setPoseContext(poseId);
    },
    setMuted: function (muted) {
      kikiMuted = !!muted;
      if (kikiMuted) window.stopAllKikiAudio();
      if (kikiGainNode) kikiGainNode.gain.value = kikiMuted ? 0 : kikiVolume;
      syncVoiceStatusUI(kikiMuted ? 'MUTED' : 'IDLE');
    },
    toggleMute: function () {
      window.KikiSession.setMuted(!kikiMuted);
      if (window.Kiki) {
        window.Kiki._speakOn = !kikiMuted;
        window.Kiki.updateSpeakBtn();
      }
    },
    stopAllAudio: function () {
      window.stopAllKikiAudio();
    },
    toggleMic: function () {
      if (typeof window.toggleKikiLiveMic === 'function') window.toggleKikiLiveMic();
    },
    onUserAuthenticated: function (user) {
      if (user && kikiVoiceUnlocked && kikiGreetedForUser !== user.id) {
        window.KikiSession.emitCoachEvent('page_greet', { details: 'User signed in cleanly' });
      }
    },
    onSessionCompleted: function () {
      window.stopAllKikiAudio();
    },
    unlockVoiceAndGreet: async function () {
      var ctx = ensureKikiAudioGraph();
      if (ctx && ctx.state === 'suspended') {
        try { await ctx.resume(); } catch (e) {}
      }
      kikiVoiceUnlocked = true;
      var ub = document.getElementById('kiki-voice-unlock-bar');
      if (ub) ub.style.display = 'none';
      if (window.currentUser && kikiGreetedForUser !== window.currentUser.id) {
        await window.KikiSession.emitCoachEvent('page_greet', { details: 'Voice enabled on website opening' });
      } else {
        updateKikiCaptions('Gemini Live Voice enabled. Tap the mic or ask a question anytime.');
      }
    },
    speakTextViaGemini: async function (text, charState) {
      if (kikiMuted || kikiQuotaExhausted || !text) return;
      var clean = String(text).replace(/<[^>]*>/g, '').trim().slice(0, 300);
      if (!clean) return;
      try {
        await ensureCsrf();
        var ttsRes = await origFetch('/api/kiki/tts', {
          method: 'POST',
          credentials: 'same-origin',
          headers: Object.assign({ 'Content-Type': 'application/json' }, csrfToken ? { 'X-CSRF-Token': csrfToken } : {}),
          body: JSON.stringify({ text: clean, character_state: charState || 'idle' })
        });
        var ttsData = ttsRes.ok ? await ttsRes.json() : null;
        if (ttsData && ttsData.audio_wav_b64) {
          await playKikiWavWithLipSync(ttsData.audio_wav_b64, ttsData.spoken_text || clean, charState || 'idle');
        } else {
          showKikiTextOnlyNotice(clean, clean, charState || 'idle', !!(ttsData && /quota|429/i.test(ttsData.message || '')));
        }
      } catch (e) {
        showKikiTextOnlyNotice(clean, clean, charState || 'idle', false);
      }
    },
    emitCoachEvent: async function (eventType, opts) {
      opts = opts || {};
      if (!window.currentUser || !window.currentUser.id) return;
      if (eventType === 'page_greet') {
        if (kikiGreetedForUser === window.currentUser.id || sessionStorage.getItem('ki_greeted_uid') === String(window.currentUser.id)) return;
        kikiGreetedForUser = window.currentUser.id;
        sessionStorage.setItem('ki_greeted_uid', String(window.currentUser.id));
      }
      var cdKey = eventType + ':' + (opts.poseName || '');
      var now = Date.now();
      var minGap = (eventType === 'alignment_good' ? 18000 : (eventType === 'alignment_adjust' ? 10000 : 4000));
      if (now - (kikiEventCooldowns.get(cdKey) || 0) < minGap) return;
      kikiEventCooldowns.set(cdKey, now);

      var hudFb = document.getElementById('hud-feedback');
      if (opts.details && hudFb && eventType !== 'page_greet') hudFb.innerText = opts.details;
      if (kikiMuted || kikiQuotaExhausted) {
        showKikiTextOnlyNotice(opts.details || '', opts.details || '', 'idle', kikiQuotaExhausted);
        return;
      }
      try {
        var res = await KI.api('/api/kiki/coach-event', {
          method: 'POST',
          body: {
            event_type: eventType,
            pose_name: opts.poseName || '',
            details: opts.details || '',
            current_page: kikiCurrentPage,
            conversation_id: activeKikiConvId,
            language: kikiLanguage,
            live_posture: collectLivePostureContext()
          }
        });
        if (!res || res.suppressed) return;
        if (res.conversation_id) activeKikiConvId = res.conversation_id;
        var replyTxt = res.reply_text || opts.details || '';
        if (res.quota_exhausted || res.provider_status === 'quota_exhausted') {
          showKikiTextOnlyNotice(replyTxt, replyTxt, res.character_state || 'idle', true);
          return;
        }
        if (replyTxt && hudFb && eventType !== 'page_greet') hudFb.innerText = replyTxt;
        if (eventType === 'page_greet' && replyTxt) appendKikiMsgBubble('kiki', replyTxt, false);
        if (res.audio_wav_b64) {
          await playKikiWavWithLipSync(res.audio_wav_b64, res.spoken_text || replyTxt, res.character_state || 'idle');
        } else {
          showKikiTextOnlyNotice(replyTxt, replyTxt, res.character_state || 'idle', false);
        }
      } catch (e) {}
    }
  };

  function downsampleFloat32ToInt16B64(floatChunks, inputRate, targetRate) {
    var totalLen = 0;
    for (var i = 0; i < floatChunks.length; i++) totalLen += floatChunks[i].length;
    if (!totalLen) return '';
    var merged = new Float32Array(totalLen);
    var offset = 0;
    for (var j = 0; j < floatChunks.length; j++) {
      merged.set(floatChunks[j], offset);
      offset += floatChunks[j].length;
    }
    var ratio = inputRate / targetRate;
    var outLen = Math.max(1, Math.floor(merged.length / ratio));
    var pcm = new Int16Array(outLen);
    for (var k = 0; k < outLen; k++) {
      var idx = Math.min(merged.length - 1, Math.floor(k * ratio));
      var s = Math.max(-1, Math.min(1, merged[idx]));
      pcm[k] = s < 0 ? s * 0x8000 : s * 0x7FFF;
    }
    var bytes = new Uint8Array(pcm.buffer);
    var bin = '';
    var chunkSz = 8192;
    for (var c = 0; c < bytes.length; c += chunkSz) {
      bin += String.fromCharCode.apply(null, bytes.subarray(c, c + chunkSz));
    }
    return btoa(bin);
  }

  window.toggleKikiLiveMic = async function () {
    if (!window.currentUser) {
      appendKikiMsgBubble('kiki', 'Please sign in to talk live with Kiki.', false);
      return;
    }
    if (kikiMicState.starting) return;
    if (kikiMicState.recording) {
      await stopKikiMicAndSend(true);
      return;
    }
    // Instant barge-in: pressing mic immediately stops Kiki from talking over the user
    window.stopAllKikiAudio();
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      KI.toast('Microphone access requires a supported modern browser.', 'error');
      return;
    }
    kikiMicState.starting = true;
    var micBtn = document.getElementById('kiki-mic-btn');
    if (micBtn) micBtn.classList.add('recording');
    updateKikiCaptions('Opening microphone…');
    try {
      ensureKikiAudioGraph();
      var stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
      var AC = window.AudioContext || window.webkitAudioContext;
      var recCtx = new AC();
      var src = recCtx.createMediaStreamSource(stream);
      var proc = recCtx.createScriptProcessor(4096, 1, 1);
      var silentSink = recCtx.createGain();
      silentSink.gain.value = 0;
      kikiMicState = {
        starting: false,
        recording: true,
        stream: stream,
        ctx: recCtx,
        proc: proc,
        src: src,
        sink: silentSink,
        chunks: [],
        sampleRate: recCtx.sampleRate || 48000,
        autoTimer: setTimeout(function () { if (kikiMicState.recording) stopKikiMicAndSend(true); }, 20000)
      };
      proc.onaudioprocess = function (ev) {
        if (!kikiMicState.recording) return;
        kikiMicState.chunks.push(new Float32Array(ev.inputBuffer.getChannelData(0)));
      };
      src.connect(proc);
      proc.connect(silentSink);
      silentSink.connect(recCtx.destination);
      if (micBtn) micBtn.classList.add('recording');
      if (window.Kiki && window.Kiki.setState) window.Kiki.setState('listening');
      updateKikiCaptions('Listening… speak naturally, then tap the mic button to send.');
    } catch (e) {
      kikiMicState.starting = false;
      kikiMicState.recording = false;
      if (micBtn) micBtn.classList.remove('recording');
      KI.toast('Microphone permission denied or unavailable.', 'error');
      if (window.Kiki && window.Kiki.setState) window.Kiki.setState('idle');
    }
  };

  async function stopKikiMicAndSend(shouldSend) {
    if (!kikiMicState.recording) return;
    kikiMicState.recording = false;
    if (kikiMicState.autoTimer) { clearTimeout(kikiMicState.autoTimer); kikiMicState.autoTimer = null; }
    try { if (kikiMicState.proc) kikiMicState.proc.disconnect(); } catch (e) {}
    try { if (kikiMicState.src) kikiMicState.src.disconnect(); } catch (e) {}
    try { if (kikiMicState.sink) kikiMicState.sink.disconnect(); } catch (e) {}
    try { if (kikiMicState.stream) kikiMicState.stream.getTracks().forEach(function (t) { t.stop(); }); } catch (e) {}
    try { if (kikiMicState.ctx) kikiMicState.ctx.close(); } catch (e) {}
    var micBtn = document.getElementById('kiki-mic-btn');
    if (micBtn) micBtn.classList.remove('recording');
    if (!shouldSend) return;

    var pcmB64 = downsampleFloat32ToInt16B64(kikiMicState.chunks, kikiMicState.sampleRate, 16000);
    if (!pcmB64) {
      updateKikiCaptions('No audio captured. Tap the mic and speak clearly.');
      if (window.Kiki && window.Kiki.setState) window.Kiki.setState('idle');
      return;
    }

    if (window.Kiki && window.Kiki.setState) window.Kiki.setState('thinking');
    updateKikiCaptions('Thinking with Gemini Live…');
    var stopBtn = document.getElementById('kiki-stop-stream');
    if (stopBtn) stopBtn.style.display = 'inline-block';
    if (kikiAbortController) kikiAbortController.abort();
    kikiAbortController = new AbortController();

    try {
      var res = await KI.api('/api/kiki/live/turn', {
        method: 'POST',
        body: {
          audio_pcm16_b64: pcmB64,
          conversation_id: activeKikiConvId,
          language: kikiLanguage,
          live_posture: collectLivePostureContext()
        },
        signal: kikiAbortController.signal
      });
      if (res.conversation_id) {
        var changed = activeKikiConvId !== res.conversation_id;
        activeKikiConvId = res.conversation_id;
        if (changed) window.loadKikiConversations();
      }
      if (res.user_transcript) appendKikiMsgBubble('user', res.user_transcript, false);
      var replyText = res.reply_text || '';
      if (replyText) {
        var bubble = appendKikiMsgBubble('kiki', '', false);
        if (bubble) bubble.innerHTML = renderMarkdown(replyText);
      }
      if (Array.isArray(res.follow_up_questions) && res.follow_up_questions.length) {
        var chips = document.getElementById('kiki-chips');
        if (chips) {
          chips.innerHTML = res.follow_up_questions.map(function (q) {
            return '<button type="button" class="kiki-chip" onclick="sendProductionKikiChip(this.textContent)">' + esc(q) + '</button>';
          }).join('');
        }
      }
      if (Array.isArray(res.actions) && res.actions.length) {
        executeKikiActions(res.actions);
      }
      var targetState = res.character_state || 'idle';
      if (res.quota_exhausted || res.provider_status === 'quota_exhausted') {
        showKikiTextOnlyNotice(replyText, replyText, targetState, true);
      } else if (res.audio_wav_b64) {
        await playKikiWavWithLipSync(res.audio_wav_b64, res.spoken_text || replyText, targetState);
      } else {
        showKikiTextOnlyNotice(replyText, replyText, targetState, false);
      }
    } catch (e) {
      if (e.name !== 'AbortError') {
        updateKikiCaptions('Voice turn could not reach Gemini Live right now.');
        if (window.Kiki && window.Kiki.setState) window.Kiki.setState('error');
        KI.toast(e.message || 'Voice coaching turn failed.', 'error');
      }
    } finally {
      if (stopBtn) stopBtn.style.display = 'none';
      kikiAbortController = null;
    }
  }

  window.refreshKikiStatus = async function () {
    try {
      var res = await KI.api('/api/kiki/status', { allowAnonymous: true });
      var dot = document.getElementById('kiki-conn-dot');
      var txt = document.getElementById('kiki-conn-label');
      var prov = res.provider || {};
      if (dot && txt) {
        var st = prov.state || (prov.external_llm_connected ? 'connected' : 'unconfigured');
        if (st === 'quota_exhausted') {
          dot.classList.remove('connected');
          txt.textContent = 'Gemini Quota Limit (Text Mode)';
          showKikiQuotaBanner(true, prov.last_error || 'Gemini voice quota reached — text guidance active.');
        } else if (st === 'connected' || st === 'configured') {
          dot.classList.add('connected');
          showKikiQuotaBanner(false);
          if (prov.live_audio_supported && prov.active_provider === 'gemini') {
            txt.textContent = prov.live_verified ? 'Gemini Live Connected' : 'Gemini Live Ready';
          } else {
            txt.textContent = (prov.active_provider || 'AI').toUpperCase() + (prov.live_verified ? ' Connected' : ' Configured');
          }
        } else if (st === 'degraded') {
          dot.classList.remove('connected');
          txt.textContent = 'Gemini Unavailable (Text Mode)';
        } else {
          dot.classList.remove('connected');
          txt.textContent = 'Gemini Unconfigured (Text Mode)';
        }
      }
    } catch (e) {}
  };

  window.stopKikiStreaming = function () {
    if (kikiAbortController) {
      kikiAbortController.abort();
      kikiAbortController = null;
    }
    if (kikiMicState.recording) stopKikiMicAndSend(false);
    window.stopAllKikiAudio();
    var sw = document.getElementById('kiki-stop-stream');
    if (sw) sw.style.display = 'none';
  };

  window.regenerateKikiLast = function () {
    if (lastUserPrompt) sendProductionKikiMessage(lastUserPrompt, true);
  };

  window.setKikiLanguage = function (lang) {
    kikiLanguage = ['en', 'kn', 'hi'].includes(lang) ? lang : 'en';
    localStorage.setItem('ki_kiki_lang', kikiLanguage);
  };

  window.toggleKikiExpand = function () {
    var p = document.getElementById('kiki-panel');
    var btn = document.getElementById('kiki-panel-expand');
    if (!p) return;
    var exp = p.classList.toggle('kiki-expanded');
    if (btn) btn.setAttribute('aria-label', exp ? 'Minimize Kiki panel' : 'Expand Kiki panel');
  };

  window.loadKikiConversations = async function () {
    var sel = document.getElementById('kiki-conv-select');
    if (!sel) return;
    if (!window.currentUser) {
      sel.innerHTML = '<option value="">New Chat</option>';
      return;
    }
    try {
      var res = await KI.api('/api/kiki/conversations');
      var list = res.conversations || [];
      sel.innerHTML = '<option value="">+ New Chat</option>' + list.slice(0, 15).map(function (c) {
        return '<option value="' + c.id + '">' + esc((c.title || 'Yoga Session Chat').slice(0, 28)) + '</option>';
      }).join('');
      if (activeKikiConvId) sel.value = String(activeKikiConvId);
    } catch (e) {}
  };

  window.startNewKikiConversation = function () {
    activeKikiConvId = null;
    var sel = document.getElementById('kiki-conv-select');
    if (sel) sel.value = '';
    var box = document.getElementById('kiki-messages');
    if (box) box.innerHTML = '';
    appendKikiMsgBubble('kiki', 'Started a fresh yoga conversation. Ask about alignment, breathing, routines, or recovery.', false);
  };

  window.selectKikiConversation = async function (cid) {
    if (!cid) return window.startNewKikiConversation();
    if (!window.currentUser) return Auth.open();
    try {
      var res = await KI.api('/api/kiki/conversations/' + Number(cid));
      activeKikiConvId = Number(cid);
      var box = document.getElementById('kiki-messages');
      if (box) {
        box.innerHTML = '';
        (res.messages || []).forEach(function (m) {
          appendKikiMsgBubble(m.role === 'user' ? 'user' : 'kiki', m.content || m.message || '', false);
        });
      }
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  function appendKikiMsgBubble(role, rawText, isStreaming) {
    var container = document.getElementById('kiki-messages');
    if (!container) return null;
    var row = document.createElement('div');
    row.className = 'kiki-msg ' + (role === 'user' ? 'user' : 'kiki');
    var inner = document.createElement('div');
    inner.className = 'kiki-msg-body';
    if (role === 'user') inner.textContent = rawText;
    else inner.innerHTML = renderMarkdown(rawText || (isStreaming ? 'Thinking…' : ''));
    row.appendChild(inner);
    if (role !== 'user') {
      var act = document.createElement('div');
      act.className = 'kiki-msg-actions';
      act.innerHTML = '<button type="button" class="kiki-mini-btn" onclick="regenerateKikiLast()">Regenerate</button>';
      row.appendChild(act);
    }
    container.appendChild(row);
    container.scrollTop = container.scrollHeight;
    return inner;
  }

  async function sendProductionKikiMessage(msgText, isRegen) {
    var msg = (msgText || '').trim();
    if (!msg) return;
    if (!window.currentUser) {
      appendKikiMsgBubble('kiki', 'Please sign in so I can personalize answers from your sessions.', false);
      return;
    }
    window.stopAllKikiAudio();
    lastUserPrompt = msg;
    if (!isRegen) appendKikiMsgBubble('user', msg, false);
    var bubbleBody = appendKikiMsgBubble('kiki', '', true);
    var stopBtn = document.getElementById('kiki-stop-stream');
    if (stopBtn) stopBtn.style.display = 'inline-block';

    if (kikiAbortController) kikiAbortController.abort();
    kikiAbortController = new AbortController();
    var timedOut = false;
    var timeoutId = setTimeout(function () {
      timedOut = true;
      if (kikiAbortController) kikiAbortController.abort();
    }, 45000);

    var livePosture = collectLivePostureContext();
    var ctxPose = livePosture.expected_pose_name || '';
    ensureKikiAudioGraph();
    await ensureCsrf();
    if (window.Kiki && window.Kiki.setState) window.Kiki.setState('thinking');
    updateKikiCaptions('Thinking…');

    var accumulated = '';
    try {
      var resp = await origFetch('/api/kiki/chat/stream', {
        method: 'POST',
        credentials: 'same-origin',
        headers: Object.assign({ 'Content-Type': 'application/json' }, csrfToken ? { 'X-CSRF-Token': csrfToken } : {}),
        body: JSON.stringify({
          message: msg,
          conversation_id: activeKikiConvId,
          language: kikiLanguage,
          current_pose: ctxPose,
          live_posture: livePosture
        }),
        signal: kikiAbortController.signal
      });
      if (!resp.ok || !resp.body) {
        throw new Error('Kiki service returned status ' + resp.status);
      }
      var reader = resp.body.getReader();
      var dec = new TextDecoder();
      var buf = '';
      while (true) {
        var part = await reader.read();
        if (part.done) break;
        buf += dec.decode(part.value, { stream: true });
        var events = buf.split(/\r?\n\r?\n/);
        buf = events.pop() || '';
        for (var i = 0; i < events.length; i++) {
          var evLines = events[i].split(/\r?\n/);
          for (var j = 0; j < evLines.length; j++) {
            var line = evLines[j];
            if (line.indexOf('data: ') !== 0) continue;
            try {
              var payload = JSON.parse(line.slice(6));
              if (payload.conversation_id) {
                var changed = activeKikiConvId !== payload.conversation_id;
                activeKikiConvId = payload.conversation_id;
                if (changed) window.loadKikiConversations();
              }
              if (payload.delta) {
                accumulated += payload.delta;
                bubbleBody.innerHTML = renderMarkdown(accumulated);
                var mc = document.getElementById('kiki-messages');
                if (mc) mc.scrollTop = mc.scrollHeight;
              }
              if (payload.done) {
                if (!accumulated && payload.full_text) accumulated = payload.full_text;
                bubbleBody.innerHTML = renderMarkdown(accumulated);
                if (payload.quota_exhausted || payload.provider_status === 'quota_exhausted') {
                  showKikiQuotaBanner(true, 'Gemini quota limit reached — continuing with grounded text guidance.');
                }
                if (Array.isArray(payload.actions) && payload.actions.length) {
                  executeKikiActions(payload.actions);
                }
                var fups = payload.follow_up_questions || payload.follow_ups || [];
                if (fups.length) {
                  var chips = document.getElementById('kiki-chips');
                  if (chips) {
                    chips.innerHTML = fups.map(function (q) {
                      return '<button type="button" class="kiki-chip" onclick="sendProductionKikiChip(this.textContent)">' + esc(q) + '</button>';
                    }).join('');
                  }
                }
              }
            } catch (pe) {}
          }
        }
      }
    } catch (e) {
      if (timedOut) {
        bubbleBody.innerHTML = renderMarkdown(accumulated || 'Kiki response timed out. Click Retry below.') +
          '<div style="margin-top:8px;"><button type="button" class="kiki-mini-btn" onclick="regenerateKikiLast()">Retry Request</button></div>';
      } else if (e.name !== 'AbortError') {
        bubbleBody.innerHTML = renderMarkdown(accumulated || 'Could not reach Kiki stream right now.') +
          '<div style="margin-top:8px;"><button type="button" class="kiki-mini-btn" onclick="regenerateKikiLast()">Retry Request</button></div>';
      }
    } finally {
      clearTimeout(timeoutId);
      if (stopBtn) stopBtn.style.display = 'none';
      kikiAbortController = null;
      var kSpeakBtn = document.getElementById('kiki-speak-toggle');
      var speakActive = kSpeakBtn && !kSpeakBtn.classList.contains('kiki-off');
      if (accumulated) {
        updateKikiCaptions(accumulated);
      }
      if (speakActive && accumulated && !kikiQuotaExhausted && !kikiMuted) {
        try {
          await ensureCsrf();
          var ttsRes = await origFetch('/api/kiki/tts', {
            method: 'POST',
            credentials: 'same-origin',
            headers: Object.assign({ 'Content-Type': 'application/json' }, csrfToken ? { 'X-CSRF-Token': csrfToken } : {}),
            body: JSON.stringify({
              text: accumulated,
              character_state: (window.Kiki && window.Kiki._state) || 'idle'
            })
          });
          var ttsData = ttsRes.ok ? await ttsRes.json() : null;
          if (ttsData && ttsData.audio_wav_b64) {
            await playKikiWavWithLipSync(ttsData.audio_wav_b64, ttsData.spoken_text || accumulated, 'idle');
          } else {
            showKikiTextOnlyNotice(accumulated, accumulated, 'idle', !!(ttsData && /quota|429/i.test(ttsData.message || '')));
          }
        } catch (ttsErr) {
          showKikiTextOnlyNotice(accumulated, accumulated, 'idle', false);
        }
      } else {
        if (kikiQuotaExhausted) showKikiTextOnlyNotice(accumulated, accumulated, 'idle', true);
        else if (window.Kiki && window.Kiki.setState && window.Kiki._state === 'thinking') window.Kiki.setState('idle');
      }
    }
  }

  window.sendProductionKikiChip = function (txt) { sendProductionKikiMessage(txt, false); };

  window.openKikiMemoryModal = async function () {
    if (!window.currentUser) return Auth.open();
    var m = document.getElementById('modal-kiki-memory');
    if (m) m.style.display = 'flex';
    try {
      var res = await KI.api('/api/kiki/memory');
      var cb = document.getElementById('kiki-memory-consent-cb');
      if (cb) cb.checked = !!(res.preferences ? res.preferences.memory_consent : res.memory_enabled);
      var list = document.getElementById('kiki-memory-list');
      if (list) {
        var items = res.memories || [];
        list.innerHTML = items.length
          ? items.map(function (it) {
              var val = it.memory_value || it.memory_text || '';
              return '<div style="display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid var(--border-subtle);font-size:12.5px;"><span><b>' + esc(it.category || it.memory_key || 'note') + ':</b> ' + esc(val) + '</span><button class="kiki-mini-btn" onclick="deleteKikiMemoryItem(' + it.id + ')">Remove</button></div>';
            }).join('')
          : '<div style="color:var(--muted);font-size:12.5px;">No saved personal memories yet.</div>';
      }
    } catch (e) {}
  };

  window.toggleKikiMemoryConsent = async function (enabled) {
    try {
      await KI.api('/api/kiki/memory', { method: 'POST', body: { memory_consent: !!enabled } });
      KI.toast(enabled ? 'Personal memory enabled.' : 'Personal memory paused.', 'success');
    } catch (e) {}
  };

  window.deleteKikiMemoryItem = async function (mid) {
    await KI.api('/api/kiki/memory?memory_id=' + mid, { method: 'DELETE' });
    window.openKikiMemoryModal();
  };

  /* =========================================================
     3. FIND A YOGA TEACHER + PRIVATE MESSAGING + TEACHER STUDIO
     ========================================================= */
  window.loadTeachersDirectory = async function () {
    var grid = document.getElementById('teachers-grid');
    if (!grid) return;
    var q = (document.getElementById('teacher-search-q')?.value || '').trim();
    var spec = (document.getElementById('teacher-filter-spec')?.value || '').trim();
    var mode = (document.getElementById('teacher-filter-mode')?.value || '').trim();
    var params = new URLSearchParams();
    if (q) params.set('q', q);
    if (spec) params.set('specialization', spec);
    if (mode) params.set('mode', mode);
    try {
      var res = await KI.api('/api/teachers?' + params.toString(), { allowAnonymous: true });
      var list = res.teachers || [];
      if (!list.length) {
        grid.innerHTML = '<div class="empty-state"><div style="margin-bottom:10px;color:var(--muted);">' + kiIcon('user', 36) + '</div><div style="font-weight:700;font-size:16px;">No verified yoga teachers match this filter yet.</div><p style="font-size:13px;margin-top:6px;">Genuine certified yoga teachers can apply using Teacher Onboarding above. Profiles appear only after admin review.</p></div>';
        return;
      }
      grid.innerHTML = list.map(function (t) {
        var av = t.photo_url ? '<img src="' + esc(t.photo_url) + '" alt="' + esc(t.full_name) + '" class="teacher-avatar" loading="lazy">' : '<div class="teacher-avatar">' + esc((t.full_name || 'T')[0].toUpperCase()) + '</div>';
        return '<div class="teacher-card">' +
          '<div class="teacher-head">' + av +
          '<div><div style="font-weight:800;font-size:17px;">' + esc(t.full_name) + '</div><div class="verified-badge">' + kiIcon('check', 12) + ' Verified Instructor</div><div style="font-size:12px;color:var(--muted);margin-top:4px;">' + esc(t.location || 'Remote') + ' • ' + t.years_experience + ' yrs exp</div></div></div>' +
          '<div style="font-size:13px;color:var(--muted);">' + esc(t.bio || '').slice(0, 140) + '</div>' +
          '<div class="pose-meta-chips"><span class="pose-meta-chip">' + esc(t.specialization) + '</span><span class="pose-meta-chip">' + esc(t.languages) + '</span><span class="pose-meta-chip">' + esc(t.availability_mode) + '</span></div>' +
          '<div style="display:flex;gap:10px;margin-top:auto;">' +
            '<button class="btn btn-secondary" style="flex:1;min-height:38px;font-size:12px;" onclick="viewTeacherProfile(' + t.id + ')">Profile</button>' +
            '<button class="btn btn-terracotta" style="flex:1;min-height:38px;font-size:12px;" onclick="startTeacherChat(' + t.user_id + ')">Message Teacher</button>' +
          '</div></div>';
      }).join('');
    } catch (e) {}
  };

  window.viewTeacherProfile = async function (tid) {
    try {
      var res = await KI.api('/api/teachers/' + tid, { allowAnonymous: true });
      var t = res.teacher;
      if (!t) return;
      var modal = document.getElementById('modal-teacher-detail');
      var body = document.getElementById('teacher-detail-body');
      var contact = '';
      if (t.contact_public_consent && (t.verified_email || t.phone)) {
        contact = '<div style="margin-top:10px;font-size:13px;"><strong>Direct Contact:</strong> ' + esc(t.verified_email || '') + ' ' + esc(t.phone || '') + '</div>';
      }
      body.innerHTML =
        '<h2 style="font-size:26px;margin-bottom:4px;">' + esc(t.full_name) + '</h2>' +
        '<div class="verified-badge" style="margin-bottom:12px;">' + kiIcon('check', 12) + ' Admin-Verified Yoga Teacher</div>' +
        '<p style="font-size:14px;color:var(--muted);margin-bottom:12px;">' + esc(t.bio || '') + '</p>' +
        '<div style="font-size:13px;line-height:1.7;">' +
          '<div><strong>Qualifications:</strong> ' + esc(t.qualifications) + '</div>' +
          '<div><strong>Certifications:</strong> ' + esc(t.certifications || 'Listed on review') + '</div>' +
          '<div><strong>Specialization:</strong> ' + esc(t.specialization) + ' • <strong>Languages:</strong> ' + esc(t.languages) + '</div>' +
          '<div><strong>Availability:</strong> ' + esc(t.availability_mode) + (t.consultation_available ? ' (Consultations open)' : '') + '</div>' +
          (t.pricing_note ? '<div><strong>Pricing Note:</strong> ' + esc(t.pricing_note) + '</div>' : '') +
          contact +
        '</div>' +
        '<div style="display:flex;gap:10px;margin-top:18px;flex-wrap:wrap;">' +
          '<button class="btn btn-terracotta" onclick="document.getElementById(\'modal-teacher-detail\').style.display=\'none\';startTeacherChat(' + t.user_id + ')">Start Private Chat →</button>' +
        '</div>' +
        '<div style="margin-top:18px;padding-top:14px;border-top:1px solid var(--border-subtle);">' +
          '<h4 style="font-size:14px;margin-bottom:8px;">Verified Customer Reviews</h4>' +
          '<div id="teacher-reviews-box" style="font-size:13px;color:var(--muted);">Loading reviews...</div>' +
          '<div style="display:flex;gap:8px;margin-top:10px;flex-wrap:wrap;">' +
            '<select id="teacher-rev-rating" class="form-input-prod" style="width:110px;"><option value="5">5 / 5</option><option value="4">4 / 5</option><option value="3">3 / 5</option><option value="2">2 / 5</option><option value="1">1 / 5</option></select>' +
            '<input id="teacher-rev-text" class="form-input-prod" style="flex:1;" placeholder="Review (only after interacting with this teacher)">' +
            '<button class="btn btn-secondary" style="min-height:38px;padding:6px 12px;" onclick="submitTeacherReview(' + tid + ')">Submit Review</button>' +
          '</div>' +
        '</div>';
      modal.style.display = 'flex';
      window.loadTeacherReviews(tid);
    } catch (e) {}
  };

  window.loadTeacherReviews = async function (tid) {
    var box = document.getElementById('teacher-reviews-box');
    if (!box) return;
    try {
      var res = await KI.api('/api/teachers/' + tid + '/reviews', { allowAnonymous: true });
      var list = res.reviews || [];
      box.innerHTML = list.length
        ? ('<div style="margin-bottom:6px;">Average: <b>' + res.average_rating + ' / 5</b> (' + res.count + ' review(s))</div>' +
           list.map(function (r) {
             return '<div style="padding:6px 0;border-bottom:1px solid var(--border-subtle);"><b>' + esc(r.customer_name) + '</b> (' + r.rating + '/5): ' + esc(r.review_text) + '</div>';
           }).join(''))
        : 'No verified reviews yet.';
    } catch (e) {}
  };

  window.submitTeacherReview = async function (tid) {
    if (!window.currentUser) return Auth.open('Sign in to post a review.');
    var rating = Number(document.getElementById('teacher-rev-rating')?.value || 5);
    var text = (document.getElementById('teacher-rev-text')?.value || '').trim();
    try {
      await KI.api('/api/teachers/' + tid + '/reviews', { method: 'POST', body: { rating: rating, review_text: text } });
      KI.toast('Verified review saved.', 'success');
      window.loadTeacherReviews(tid);
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  window.previewTeacherAppPhoto = function (input) {
    var img = document.getElementById('teacher-apply-photo-preview');
    var lbl = document.getElementById('teacher-apply-photo-name');
    if (lbl) lbl.textContent = (input && input.files && input.files[0]) ? input.files[0].name : 'No photo selected';
    if (!img) return;
    if (input && input.files && input.files[0]) {
      var reader = new FileReader();
      reader.onload = function (ev) {
        img.src = ev.target.result;
        img.style.display = 'block';
      };
      reader.readAsDataURL(input.files[0]);
    } else {
      img.style.display = 'none';
    }
  };

  window.updateTeacherCertFileLabel = function (input) {
    var lbl = document.getElementById('teacher-apply-cert-name');
    if (lbl) lbl.textContent = (input && input.files && input.files[0]) ? input.files[0].name : 'No certificate selected';
  };

  window.submitTeacherApplication = async function (ev) {
    if (ev) ev.preventDefault();
    if (!window.currentUser) return Auth.open('Please sign in first to submit a teacher application.');
    var formEl = document.getElementById('form-teacher-apply');
    var errEl = document.getElementById('teacher-apply-error');
    if (errEl) { errEl.style.display = 'none'; errEl.textContent = ''; }
    var fullName = (formEl.querySelector('[name="full_name"]')?.value || '').trim();
    var spec = (formEl.querySelector('[name="specialization"]')?.value || '').trim();
    var quals = (formEl.querySelector('[name="qualifications"]')?.value || '').trim();
    var langs = (formEl.querySelector('[name="languages"]')?.value || '').split(',').map(function (s) { return s.trim(); }).filter(Boolean);
    if (!fullName || !spec || !quals || !langs.length) {
      var msg = 'Please complete your legal name, languages, specialization, and RYT qualifications.';
      if (errEl) { errEl.textContent = msg; errEl.style.display = 'block'; }
      return KI.toast(msg, 'error');
    }
    var photoInput = formEl.querySelector('input[name="photo"]');
    var certInput = formEl.querySelector('input[name="private_cert"]');
    var submitBtn = document.getElementById('btn-teacher-apply-submit');
    if (submitBtn) submitBtn.disabled = true;
    var photoUrl = formEl.dataset.existingPhotoUrl || '';
    try {
      if (photoInput && photoInput.files && photoInput.files[0]) {
        var ufd = new FormData();
        ufd.append('file', photoInput.files[0]);
        var upResp = await origFetch('/api/uploads/image', {
          method: 'POST', credentials: 'same-origin',
          headers: csrfToken ? { 'X-CSRF-Token': csrfToken } : {}, body: ufd
        });
        var upJson = await upResp.json();
        if (!upResp.ok) throw new Error(upJson.message || 'Photo upload failed.');
        photoUrl = upJson.url || '';
      }
      var availMode = (formEl.querySelector('[name="availability_mode"]')?.value || 'both');
      var payload = {
        full_name: fullName,
        verified_email: window.currentUser.email || '',
        phone: (formEl.querySelector('[name="phone"]')?.value || '').trim(),
        location: (formEl.querySelector('[name="location"]')?.value || '').trim(),
        languages: langs,
        specialization: spec,
        years_experience: Number(formEl.querySelector('[name="years_experience"]')?.value || 0),
        qualifications: quals,
        certifications: (formEl.querySelector('[name="certifications"]')?.value || '').trim(),
        bio: (formEl.querySelector('[name="bio"]')?.value || '').trim() || 'Yoga instructor applicant.',
        online_available: availMode === 'both' || availMode === 'online',
        offline_available: availMode === 'both' || availMode === 'offline',
        availability_mode: availMode,
        contact_public_consent: !!formEl.querySelector('[name="public_contact_consent"]')?.checked,
        photo_url: photoUrl
      };
      var d = await KI.api('/api/teachers/apply', { method: 'POST', body: payload });
      if (certInput && certInput.files && certInput.files[0]) {
        var cfd = new FormData();
        cfd.append('file', certInput.files[0]);
        await origFetch('/api/teachers/certification', {
          method: 'POST', credentials: 'same-origin',
          headers: csrfToken ? { 'X-CSRF-Token': csrfToken } : {}, body: cfd
        });
      }
      KI.toast(d.message || 'Teacher application submitted for review.', 'success');
      document.getElementById('modal-teacher-apply').style.display = 'none';
      loadMyTeacherProfile();
    } catch (e) {
      if (errEl) { errEl.textContent = e.message; errEl.style.display = 'block'; }
      KI.toast(e.message, 'error');
    } finally {
      if (submitBtn) submitBtn.disabled = false;
    }
  };

  window.openTeacherApplyModalPrefilled = async function () {
    var modal = document.getElementById('modal-teacher-apply');
    var formEl = document.getElementById('form-teacher-apply');
    if (!modal || !formEl) return;
    try {
      var res = await KI.api('/api/teachers/me');
      var t = res.profile || res.teacher;
      if (t) {
        if (formEl.querySelector('[name="full_name"]')) formEl.querySelector('[name="full_name"]').value = t.full_name || '';
        if (formEl.querySelector('[name="phone"]')) formEl.querySelector('[name="phone"]').value = t.phone || '';
        if (formEl.querySelector('[name="location"]')) formEl.querySelector('[name="location"]').value = t.location || '';
        if (formEl.querySelector('[name="languages"]')) formEl.querySelector('[name="languages"]').value = t.languages || '';
        if (formEl.querySelector('[name="specialization"]')) formEl.querySelector('[name="specialization"]').value = t.specialization || '';
        if (formEl.querySelector('[name="years_experience"]')) formEl.querySelector('[name="years_experience"]').value = t.years_experience || 0;
        if (formEl.querySelector('[name="qualifications"]')) formEl.querySelector('[name="qualifications"]').value = t.qualifications || '';
        if (formEl.querySelector('[name="certifications"]')) formEl.querySelector('[name="certifications"]').value = t.certifications || '';
        if (formEl.querySelector('[name="bio"]')) formEl.querySelector('[name="bio"]').value = t.bio || '';
        if (formEl.querySelector('[name="availability_mode"]')) formEl.querySelector('[name="availability_mode"]').value = t.availability_mode || 'both';
        formEl.dataset.existingPhotoUrl = t.photo_url || '';
      }
    } catch (e) {}
    modal.style.display = 'flex';
  };

  window.loadMyTeacherProfile = async function () {
    if (!window.currentUser) return;
    try {
      var res = await KI.api('/api/teachers/me');
      var el = document.getElementById('teacher-studio-status');
      if (!el) return;
      var t = res.profile || res.teacher;
      if (!t) {
        el.innerHTML = '<div class="empty-state"><h3>Not registered as a Yoga Teacher yet</h3><p style="font-size:13px;margin:8px 0 16px;">Apply with your real credentials. An administrator reviews every application before your profile goes live.</p><button class="btn btn-terracotta" onclick="openTeacherApplyModalPrefilled()">Apply as Yoga Teacher</button></div>';
      } else {
        var st = String(t.verification_status || 'pending').toLowerCase();
        var resubmitBtn = (st === 'changes_requested' || st === 'rejected' || st === 'pending')
          ? '<button class="btn btn-terracotta" onclick="openTeacherApplyModalPrefilled()">Edit &amp; Resubmit Application</button>'
          : '';
        el.innerHTML = '<div class="card"><h3>Instructor Status: <span style="color:var(--pink-light);text-transform:uppercase;">' + esc(t.verification_status.replace(/_/g, ' ')) + '</span></h3>' +
          '<p style="font-size:13.5px;color:var(--muted);margin-top:6px;">' + esc(t.full_name) + ' • ' + esc(t.specialization) + ' • ' + esc(t.verification_notes || 'Waiting for verification review.') + '</p>' +
          '<div style="margin-top:14px;display:flex;gap:10px;flex-wrap:wrap;align-items:center;">' +
            resubmitBtn +
            '<label class="btn btn-secondary" style="cursor:pointer;">Upload Private Certification (PDF/Image)<input type="file" accept=".pdf,.jpg,.jpeg,.png,.webp" style="display:none;" onchange="uploadPrivateCert(this.files[0])"></label>' +
            '<button class="btn btn-secondary" onclick="switchView(\'messages\')">Open Student Messages →</button>' +
          '</div></div>';
      }
    } catch (e) {}
  };

  window.uploadPrivateCert = async function (file) {
    if (!file) return;
    var fd = new FormData();
    fd.append('file', file);
    try {
      var r = await origFetch('/api/teachers/certification', {
        method: 'POST', credentials: 'same-origin',
        headers: csrfToken ? { 'X-CSRF-Token': csrfToken } : {}, body: fd
      });
      var d = await r.json();
      if (!r.ok) throw new Error(d.message || 'Certification upload failed.');
      KI.toast('Certification uploaded to private storage (Admin-only access).', 'success');
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  window.startTeacherChat = async function (teacherUserId) {
    if (!window.currentUser) return Auth.open('Please sign in to message this teacher.');
    try {
      var res = await KI.api('/api/messages/conversations', { method: 'POST', body: { teacher_user_id: teacherUserId } });
      activeConversationId = res.conversation.id;
      switchView('messages');
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  window.loadMessagesView = async function () {
    if (!window.currentUser) return;
    try {
      var res = await KI.api('/api/messages/conversations');
      var list = res.conversations || [];
      var badge = document.getElementById('nav-msg-unread');
      if (badge) {
        var tot = Number(res.unread_total || 0);
        badge.textContent = tot;
        badge.style.display = tot > 0 ? 'inline-flex' : 'none';
      }
      var sb = document.getElementById('msg-conversations-list');
      if (sb) {
        sb.innerHTML = list.length
          ? list.map(function (c) {
              var other = Number(c.customer_id) === Number(window.currentUser.id) ? c.teacher_name : c.customer_name;
              var unread = Number(c.customer_id) === Number(window.currentUser.id) ? c.customer_unread : c.teacher_unread;
              var activeCls = activeConversationId === c.id ? ' active' : '';
              return '<button type="button" class="msg-thread-item' + activeCls + '" onclick="openConversationThread(' + c.id + ')">' +
                '<div style="display:flex;justify-content:space-between;font-weight:700;font-size:13.5px;"><span>' + esc(other) + '</span>' + (unread ? '<span class="nav-badge-count">' + unread + '</span>' : '') + '</div>' +
                '<div style="font-size:11.5px;color:var(--dim);margin-top:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">' + esc(c.last_message_preview || 'No messages yet') + '</div></button>';
            }).join('')
          : '<div style="padding:14px;color:var(--muted);font-size:13px;">No conversations yet. Find a verified yoga teacher to begin.</div>';
      }
      if (!activeConversationId && list.length) activeConversationId = list[0].id;
      if (activeConversationId) await openConversationThread(activeConversationId);
    } catch (e) {}
  };

  var activeTeacherUserId = null;

  window.openConversationThread = async function (convId) {
    activeConversationId = convId;
    try {
      var res = await KI.api('/api/messages/' + convId);
      var conv = res.conversation;
      activeTeacherUserId = Number(conv.teacher_id);
      var msgs = res.messages || [];
      var head = document.getElementById('msg-active-header');
      var body = document.getElementById('msg-active-body');
      var otherName = Number(conv.customer_id) === Number(window.currentUser.id) ? conv.teacher_name : conv.customer_name;
      if (head) {
        var pres = res.other_presence || {};
        var presTag = pres.hidden_by_privacy ? '' : (pres.online ? ' <span class="verified-badge">● Online</span>' : '');
        head.innerHTML = '<div><strong>' + esc(otherName) + '</strong>' + presTag + (res.other_typing ? ' <span style="font-size:11.5px;color:var(--teal);">typing…</span>' : '') + '</div>' +
          '<div style="display:flex;gap:8px;flex-wrap:wrap;">' +
            '<button class="kiki-mini-btn" onclick="openShareProgressModal(' + convId + ')">Share Progress Summary</button>' +
            '<button class="kiki-mini-btn" onclick="bookTeacherConsultation(' + convId + ')">Book Session</button>' +
            '<button class="kiki-mini-btn" onclick="reportTeacherThread(' + convId + ')">Report</button>' +
          '</div>';
      }
      if (body) {
        body.innerHTML = msgs.map(function (m) {
          var mine = Number(m.sender_id) === Number(window.currentUser.id);
          var extra = '';
          if (m.attachment_url) extra += '<div style="margin-top:6px;"><img src="' + esc(m.attachment_url) + '" alt="Attachment" style="max-width:200px;border-radius:8px;" loading="lazy"></div>';
          if (m.shared_report_id) extra += '<div style="margin-top:6px;padding:8px;border-radius:8px;background:rgba(0,0,0,0.18);font-size:12px;">Shared Progress Report #' + m.shared_report_id + '</div>';
          return '<div class="msg-bubble' + (mine ? ' mine' : '') + '">' + esc(m.body) + extra + '<div class="msg-bubble-meta">' + esc(m.created_at) + (mine && m.is_read ? ' • Read' : '') + '</div></div>';
        }).join('');
        body.scrollTop = body.scrollHeight;
      }
    } catch (e) {}
  };

  window.sendConversationMessage = async function (ev) {
    if (ev) ev.preventDefault();
    if (!activeConversationId) return;
    var inp = document.getElementById('msg-compose-input');
    var fileInp = document.getElementById('msg-compose-file');
    var text = (inp?.value || '').trim();
    if (!text && !(fileInp?.files?.length)) return;
    try {
      var attUrl = '';
      var attName = '';
      if (fileInp && fileInp.files && fileInp.files[0]) {
        var fd = new FormData();
        fd.append('file', fileInp.files[0]);
        var r = await origFetch('/api/uploads/image', {
          method: 'POST', credentials: 'same-origin',
          headers: csrfToken ? { 'X-CSRF-Token': csrfToken } : {}, body: fd
        });
        var upRes = await r.json();
        if (!r.ok) throw new Error(upRes.message || 'Image upload failed');
        attUrl = upRes.url || '';
        attName = upRes.filename || '';
        fileInp.value = '';
      }
      await KI.api('/api/messages/' + activeConversationId, {
        method: 'POST',
        body: { body: text, attachment_url: attUrl, attachment_name: attName }
      });
      inp.value = '';
      await openConversationThread(activeConversationId);
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  window.openShareProgressModal = async function (convId) {
    if (!confirm('Consent check: Share your average accuracy, session count, and common joint adjustments with this verified teacher?')) return;
    try {
      await KI.api('/api/reports/share', {
        method: 'POST',
        body: { teacher_user_id: activeTeacherUserId || 0, conversation_id: convId, consent: true, include_mistakes: true, title: 'My KI.AI Practice Summary' }
      });
      KI.toast('Progress summary shared with teacher.', 'success');
      await openConversationThread(convId);
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  window.bookTeacherConsultation = async function (convId) {
    var sched = prompt('Enter preferred date/time (e.g., 2026-12-28 10:00 AM):', '2026-12-28 10:00');
    if (!sched) return;
    try {
      await KI.api('/api/appointments', { method: 'POST', body: { teacher_user_id: activeTeacherUserId || 0, scheduled_at: sched, mode: 'online', notes: '1-on-1 alignment review' } });
      KI.toast('Appointment request sent!', 'success');
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  window.reportTeacherThread = async function (convId) {
    var reason = prompt('Reason for reporting this conversation to Admin:');
    if (!reason) return;
    try {
      await KI.api('/api/messages/' + convId + '/report', { method: 'POST', body: { reason: reason } });
      KI.toast('Report submitted for administrative review.', 'success');
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  /* =========================================================
     4. PROFILE, 2FA, DEVICES, ACCOUNT SWITCHER & RESET
     ========================================================= */
  window.loadSecurityProfileView = async function () {
    if (!window.currentUser) return;
    try {
      var [profRes, sessRes, accRes] = await Promise.all([
        KI.api('/api/profile'),
        KI.api('/api/auth/sessions'),
        KI.api('/api/auth/accounts')
      ]);
      var p = profRes.profile || {};
      if (document.getElementById('prof-mobility-input')) document.getElementById('prof-mobility-input').value = p.mobility_limitations || '';
      if (document.getElementById('prof-injury-input')) document.getElementById('prof-injury-input').value = p.injury_notes || '';

      var secBadge = document.getElementById('prof-security-status');
      if (secBadge) {
        secBadge.innerHTML = 'Email Verified: <b>' + (p.email_verified ? 'Yes' : 'Pending') + '</b> • 2FA: <b>' + (p.totp_enabled ? 'Enabled' : 'Off') + '</b>';
      }

      var devEl = document.getElementById('prof-devices-list');
      if (devEl) {
        var list = sessRes.sessions || [];
        devEl.innerHTML = list.length
          ? list.map(function (s) {
              return '<div style="display:flex;justify-content:space-between;align-items:center;padding:8px 0;border-bottom:1px solid var(--border-subtle);font-size:13px;">' +
                '<div><b>' + esc(s.device_name) + '</b>' + (s.is_current ? ' <span class="verified-badge">Current</span>' : '') + '<div style="font-size:11px;color:var(--dim);">Expires: ' + esc(s.expires_at) + '</div></div>' +
                '<button class="kiki-mini-btn" onclick="revokeSingleSession(\'' + esc(s.id) + '\')">Revoke</button></div>';
            }).join('')
          : '<div style="font-size:13px;color:var(--muted);">Active browser session.</div>';
      }

      var accEl = document.getElementById('prof-accounts-list');
      if (accEl) {
        var accs = accRes.accounts || [];
        accEl.innerHTML = accs.map(function (a) {
          return '<div style="display:flex;justify-content:space-between;align-items:center;padding:8px 0;border-bottom:1px solid var(--border-subtle);font-size:13px;">' +
            '<span>' + esc(a.name) + ' (' + esc(a.email) + ')</span>' +
            (a.is_current ? '<span class="verified-badge">Active</span>' : '<button class="kiki-mini-btn" onclick="switchStoredAccount(' + a.id + ')">Switch</button>') + '</div>';
        }).join('') || '<div style="font-size:13px;color:var(--muted);">Sign in with another account to switch seamlessly.</div>';
      }
    } catch (e) {}
  };

  window.saveSecurityProfile = async function () {
    try {
      await KI.api('/api/profile', {
        method: 'POST',
        body: {
          mobility_limitations: document.getElementById('prof-mobility-input')?.value || '',
          injury_notes: document.getElementById('prof-injury-input')?.value || ''
        }
      });
      KI.toast('Profile limitations updated.', 'success');
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  window.setupUser2FA = async function () {
    try {
      var res = await KI.api('/api/auth/2fa/setup', { method: 'POST' });
      var code = prompt('Add secret to your Authenticator app: ' + res.secret + '\nBackup codes: ' + (res.backup_codes || []).join(', ') + '\n\nEnter 6-digit code from app to enable 2FA:');
      if (!code) return;
      await KI.api('/api/auth/2fa/enable', { method: 'POST', body: { code: code } });
      KI.toast('Two-factor authentication enabled!', 'success');
      window.loadSecurityProfileView();
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  window.revokeSingleSession = async function (sid) {
    await KI.api('/api/auth/sessions/' + encodeURIComponent(sid) + '/revoke', { method: 'POST' });
    window.loadSecurityProfileView();
  };

  window.logoutAllDevicesAction = async function () {
    if (!confirm('Sign out of all devices everywhere?')) return;
    await KI.api('/api/auth/logout-all', { method: 'POST' });
    window.location.reload();
  };

  window.switchStoredAccount = async function (uid) {
    try {
      await KI.api('/api/auth/switch-account', { method: 'POST', body: { user_id: uid } });
      window.location.reload();
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  window.openPrivacyTermsModal = function () {
    var m = document.getElementById('modal-privacy-terms');
    if (m) m.style.display = 'flex';
  };

  window.openForgotPasswordModal = function () {
    var m = document.getElementById('modal-forgot-password');
    if (!m) return;
    var emailEl = document.getElementById('fp-email-input');
    var loginEmail = document.getElementById('login-email');
    if (emailEl) emailEl.value = (loginEmail && loginEmail.value.trim()) ? loginEmail.value.trim() : '';
    var confirmBox = document.getElementById('fp-step-confirm');
    if (confirmBox) confirmBox.style.display = 'none';
    m.style.display = 'flex';
  };

  window.requestPasswordResetAction = async function () {
    var email = (document.getElementById('fp-email-input')?.value || '').trim();
    if (!email || email.indexOf('@') === -1) { KI.toast('Enter your account email address.', 'error'); return; }
    try {
      var res = await KI.api('/api/auth/forgot-password', { method: 'POST', body: { email: email }, allowAnonymous: true });
      var confirmBox = document.getElementById('fp-step-confirm');
      var statusEl = document.getElementById('fp-status-msg');
      var tokInput = document.getElementById('fp-token-input');
      if (confirmBox) confirmBox.style.display = 'flex';
      if (statusEl) statusEl.textContent = res.message + (res.dev_reset_token ? ' (Development token filled below.)' : ' Check your email for the reset token.');
      if (tokInput && res.dev_reset_token) tokInput.value = res.dev_reset_token;
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  window.confirmPasswordResetAction = async function () {
    var tok = (document.getElementById('fp-token-input')?.value || '').trim();
    var npw = (document.getElementById('fp-newpw-input')?.value || '').trim();
    if (!tok || npw.length < 8) { KI.toast('Reset token and 8+ character password are required.', 'error'); return; }
    try {
      await KI.api('/api/auth/reset-password', { method: 'POST', body: { token: tok, new_password: npw }, allowAnonymous: true });
      document.getElementById('modal-forgot-password').style.display = 'none';
      document.getElementById('fp-token-input').value = '';
      document.getElementById('fp-newpw-input').value = '';
      KI.toast('Password updated. Sign in manually with your new password.', 'success');
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  window.submitForgotPassword = window.openForgotPasswordModal;

  window.deleteMyAccountAction = async function () {
    var pw = prompt('Enter your password (or type DELETE if Google account) to permanently delete your KI.AI account:');
    if (!pw) return;
    try {
      await KI.api('/api/auth/account', { method: 'DELETE', body: { password: pw, confirm: 'DELETE' } });
      KI.toast('Account deleted.', 'info');
      window.location.reload();
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  var msgErrCount = 0;
  var unreadPollTimer = null;
  var unreadErrCount = 0;

  function scheduleMessagePoll() {
    if (msgPollTimer) { clearTimeout(msgPollTimer); msgPollTimer = null; }
    var delay = Math.min(36000, 4500 * Math.pow(2, msgErrCount));
    msgPollTimer = setTimeout(async function () {
      if (document.body.dataset.view === 'messages' && activeConversationId && !document.hidden) {
        try {
          await window.openConversationThread(activeConversationId);
          msgErrCount = 0;
        } catch (e) {
          msgErrCount = Math.min(3, msgErrCount + 1);
        }
      }
      if (document.body.dataset.view === 'messages') scheduleMessagePoll();
    }, delay);
  }

  /* Hook switchView cleanly */
  var origSwitchView = window.switchView;
  window.switchView = function (viewName, skipHistory) {
    if (typeof origSwitchView === 'function') origSwitchView(viewName, skipHistory);
    if (msgPollTimer) { clearTimeout(msgPollTimer); msgPollTimer = null; }
    msgErrCount = 0;
    if (viewName === 'progress') window.loadProductionDashboard();
    if (viewName === 'teachers') window.loadTeachersDirectory();
    if (viewName === 'teacher-dashboard') window.loadMyTeacherProfile();
    if (viewName === 'profile') window.loadSecurityProfileView();
    if (viewName === 'messages') {
      window.loadMessagesView();
      scheduleMessagePoll();
    }
  };

  function scheduleUnreadPoll() {
    if (unreadPollTimer) clearTimeout(unreadPollTimer);
    var delay = Math.min(120000, 15000 * Math.pow(2, unreadErrCount));
    unreadPollTimer = setTimeout(async function () {
      if (window.currentUser && window.currentUser.id && !document.hidden) {
        try {
          var r = await KI.api('/api/messages/conversations');
          unreadErrCount = 0;
          var b = document.getElementById('nav-msg-unread');
          if (b) {
            var n = Number(r.unread_total || 0);
            b.textContent = n;
            b.style.display = n > 0 ? 'inline-flex' : 'none';
          }
        } catch (e) {
          unreadErrCount = Math.min(3, unreadErrCount + 1);
        }
      }
      scheduleUnreadPoll();
    }, delay);
  }

  /* Wire Kiki form submission to real SSE streaming + connect initial boot */
  document.addEventListener('DOMContentLoaded', function () {
    applyTheme(localStorage.getItem('ki_theme') || 'dark');
    ensureCsrf();
    window.refreshKikiStatus();
    window.loadKikiConversations();

    var kForm = document.getElementById('kiki-form');
    if (kForm) {
      kForm.addEventListener('submit', function (ev) {
        ev.preventDefault();
        ev.stopImmediatePropagation();
        var inp = document.getElementById('kiki-input');
        var val = (inp?.value || '').trim();
        if (!val) return;
        inp.value = '';
        sendProductionKikiMessage(val, false);
      }, true);
    }

    var langSel = document.getElementById('kiki-lang-select');
    if (langSel) langSel.value = kikiLanguage;

    var volSlider = document.getElementById('kiki-vol-slider');
    if (volSlider) volSlider.value = String(kikiVolume);
    var ccBtn = document.getElementById('kiki-cc-toggle');
    if (ccBtn) ccBtn.classList.toggle('active', kikiCaptionsOn);
    updateKikiCaptions();

    /* Adaptive exponential-backoff unread message badge refresh */
    scheduleUnreadPoll();
  });
})();
