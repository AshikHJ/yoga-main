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
  async function ensureCsrf() {
    if (csrfToken) return csrfToken;
    try {
      var r = await fetch('/api/auth/csrf', { credentials: 'same-origin' });
      var d = await r.json();
      if (d && d.csrf_token) csrfToken = d.csrf_token;
    } catch (e) {}
    return csrfToken;
  }

  window.updateCsrfToken = function (tok) {
    csrfToken = tok || '';
  };

  window.refreshCsrfToken = async function () {
    csrfToken = '';
    return await ensureCsrf();
  };

  var origFetch = window.fetch;
  window.fetch = function (input, init) {
    init = init || {};
    var method = (init.method || 'GET').toUpperCase();
    if (method !== 'GET' && method !== 'HEAD' && csrfToken) {
      if (init.headers instanceof Headers) {
        if (!init.headers.has('X-CSRF-Token')) init.headers.set('X-CSRF-Token', csrfToken);
      } else {
        init.headers = Object.assign({ 'X-CSRF-Token': csrfToken }, init.headers || {});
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
  window.refreshKikiStatus = async function () {
    try {
      var res = await KI.api('/api/kiki/status', { allowAnonymous: true });
      var dot = document.getElementById('kiki-conn-dot');
      var txt = document.getElementById('kiki-conn-label');
      var prov = res.provider || {};
      if (dot && txt) {
        var st = prov.state || (prov.external_llm_connected ? 'connected' : 'unconfigured');
        if (st === 'connected' || st === 'configured') {
          dot.classList.add('connected');
          txt.textContent = (prov.active_provider || 'AI').toUpperCase() + (prov.live_verified ? ' Connected' : ' Configured');
        } else if (st === 'degraded') {
          dot.classList.remove('connected');
          txt.textContent = 'AI Provider Degraded';
        } else {
          dot.classList.remove('connected');
          txt.textContent = 'Offline Yoga Coach (No API Key)';
        }
      }
    } catch (e) {}
  };

  window.stopKikiStreaming = function () {
    if (kikiAbortController) {
      kikiAbortController.abort();
      kikiAbortController = null;
    }
    if (window.speechSynthesis) window.speechSynthesis.cancel();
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
      act.innerHTML = '<button type="button" class="kiki-mini-btn" onclick="regenerateKikiLast()">↻ Regenerate</button>';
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
    lastUserPrompt = msg;
    if (!isRegen) appendKikiMsgBubble('user', msg, false);
    var bubbleBody = appendKikiMsgBubble('kiki', '', true);
    var stopBtn = document.getElementById('kiki-stop-stream');
    if (stopBtn) stopBtn.style.display = 'inline-block';

    if (kikiAbortController) kikiAbortController.abort();
    kikiAbortController = new AbortController();

    var accumulated = '';
    try {
      var resp = await origFetch('/api/kiki/chat/stream', {
        method: 'POST',
        credentials: 'same-origin',
        headers: Object.assign({ 'Content-Type': 'application/json' }, csrfToken ? { 'X-CSRF-Token': csrfToken } : {}),
        body: JSON.stringify({
          message: msg,
          conversation_id: activeKikiConvId,
          language: kikiLanguage
        }),
        signal: kikiAbortController.signal
      });
      var reader = resp.body.getReader();
      var dec = new TextDecoder();
      var buf = '';
      while (true) {
        var part = await reader.read();
        if (part.done) break;
        buf += dec.decode(part.value, { stream: true });
        var events = buf.split('\n\n');
        buf = events.pop() || '';
        for (var i = 0; i < events.length; i++) {
          var ev = events[i];
          var line = ev.split('\n').find(function (l) { return l.startsWith('data: '); });
          if (!line) continue;
          try {
            var payload = JSON.parse(line.slice(6));
            if (payload.conversation_id) activeKikiConvId = payload.conversation_id;
            if (payload.delta) {
              accumulated += payload.delta;
              bubbleBody.innerHTML = renderMarkdown(accumulated);
              var mc = document.getElementById('kiki-messages');
              if (mc) mc.scrollTop = mc.scrollHeight;
            }
            if (payload.done) {
              if (!accumulated && payload.full_text) accumulated = payload.full_text;
              bubbleBody.innerHTML = renderMarkdown(accumulated);
              if (payload.follow_ups && payload.follow_ups.length) {
                var chips = document.getElementById('kiki-chips');
                if (chips) {
                  chips.innerHTML = payload.follow_ups.map(function (q) {
                    return '<button type="button" class="kiki-chip" onclick="sendProductionKikiChip(this.textContent)">' + esc(q) + '</button>';
                  }).join('');
                }
              }
            }
          } catch (pe) {}
        }
      }
    } catch (e) {
      if (e.name !== 'AbortError') {
        bubbleBody.innerHTML = renderMarkdown(accumulated || 'Could not reach Kiki stream right now.');
      }
    } finally {
      if (stopBtn) stopBtn.style.display = 'none';
      kikiAbortController = null;
      /* Read reply aloud in natural female voice if Kiki read-aloud toggle active */
      var kSpeakBtn = document.getElementById('kiki-speak-toggle');
      var speakActive = kSpeakBtn && !kSpeakBtn.classList.contains('kiki-off');
      if (speakActive && accumulated && window.speechSynthesis) {
        var utt = new SpeechSynthesisUtterance(accumulated.replace(/[*#`]/g, '').slice(0, 600));
        var voices = window.speechSynthesis.getVoices() || [];
        var fem = voices.find(function (v) { return (v.lang || '').startsWith(kikiLanguage) && /female|samantha|karen|veena|lekha|google/i.test(v.name); })
          || voices.find(function (v) { return /female|samantha|karen|veena|lekha/i.test(v.name); });
        if (fem) utt.voice = fem;
        utt.lang = kikiLanguage === 'kn' ? 'kn-IN' : (kikiLanguage === 'hi' ? 'hi-IN' : 'en-US');
        window.speechSynthesis.speak(utt);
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
              return '<div style="display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid var(--border-subtle);font-size:12.5px;"><span><b>' + esc(it.category) + ':</b> ' + esc(it.memory_text) + '</span><button class="kiki-mini-btn" onclick="deleteKikiMemoryItem(' + it.id + ')">Remove</button></div>';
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

  window.submitTeacherApplication = async function (ev) {
    if (ev) ev.preventDefault();
    if (!window.currentUser) return Auth.open('Please sign in first to submit a teacher application.');
    var formEl = document.getElementById('form-teacher-apply');
    var photoInput = formEl.querySelector('input[name="photo"]');
    var photoUrl = '';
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
      var payload = {
        full_name: formEl.querySelector('[name="full_name"]').value.trim(),
        verified_email: window.currentUser.email || '',
        location: formEl.querySelector('[name="location"]').value.trim(),
        languages: formEl.querySelector('[name="languages"]').value.split(',').map(function (s) { return s.trim(); }).filter(Boolean),
        specialization: formEl.querySelector('[name="specialization"]').value.trim(),
        years_experience: Number(formEl.querySelector('[name="years_experience"]').value || 0),
        qualifications: formEl.querySelector('[name="qualifications"]').value.trim(),
        certifications: formEl.querySelector('[name="certifications"]').value.trim(),
        bio: formEl.querySelector('[name="bio"]').value.trim() || 'Yoga instructor applicant.',
        availability_mode: formEl.querySelector('[name="availability_mode"]').value,
        contact_public_consent: !!formEl.querySelector('[name="public_contact_consent"]').checked,
        photo_url: photoUrl
      };
      var d = await KI.api('/api/teachers/apply', { method: 'POST', body: payload });
      KI.toast(d.message || 'Teacher application submitted for review.', 'success');
      document.getElementById('modal-teacher-apply').style.display = 'none';
      loadMyTeacherProfile();
    } catch (e) { KI.toast(e.message, 'error'); }
  };

  window.loadMyTeacherProfile = async function () {
    if (!window.currentUser) return;
    try {
      var res = await KI.api('/api/teachers/me');
      var el = document.getElementById('teacher-studio-status');
      if (!el) return;
      var t = res.profile || res.teacher;
      if (!t) {
        el.innerHTML = '<div class="empty-state"><h3>Not registered as a Yoga Teacher yet</h3><p style="font-size:13px;margin:8px 0 16px;">Apply with your real credentials. An administrator reviews every application before your profile goes live.</p><button class="btn btn-terracotta" onclick="document.getElementById(\'modal-teacher-apply\').style.display=\'flex\'">Apply as Yoga Teacher</button></div>';
      } else {
        el.innerHTML = '<div class="card"><h3>Instructor Status: <span style="color:var(--pink-light);text-transform:uppercase;">' + esc(t.verification_status) + '</span></h3>' +
          '<p style="font-size:13.5px;color:var(--muted);margin-top:6px;">' + esc(t.full_name) + ' • ' + esc(t.specialization) + ' • ' + esc(t.verification_notes || 'Waiting for verification review.') + '</p>' +
          '<div style="margin-top:14px;display:flex;gap:10px;flex-wrap:wrap;align-items:center;">' +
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

  /* Hook switchView cleanly */
  var origSwitchView = window.switchView;
  window.switchView = function (viewName) {
    if (typeof origSwitchView === 'function') origSwitchView(viewName);
    if (msgPollTimer) { clearInterval(msgPollTimer); msgPollTimer = null; }
    if (viewName === 'progress') window.loadProductionDashboard();
    if (viewName === 'teachers') window.loadTeachersDirectory();
    if (viewName === 'teacher-dashboard') window.loadMyTeacherProfile();
    if (viewName === 'profile') window.loadSecurityProfileView();
    if (viewName === 'messages') {
      window.loadMessagesView();
      msgPollTimer = setInterval(function () {
        if (document.body.dataset.view === 'messages' && activeConversationId) {
          window.openConversationThread(activeConversationId);
        }
      }, 4500);
    }
  };

  /* Wire Kiki form submission to real SSE streaming + connect initial boot */
  document.addEventListener('DOMContentLoaded', function () {
    applyTheme(localStorage.getItem('ki_theme') || 'dark');
    ensureCsrf();
    window.refreshKikiStatus();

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

    /* Periodically refresh unread message badge when signed in */
    setInterval(function () {
      if (window.currentUser && window.currentUser.id) {
        KI.api('/api/messages/conversations').then(function (r) {
          var b = document.getElementById('nav-msg-unread');
          if (b) {
            var n = Number(r.unread_total || 0);
            b.textContent = n;
            b.style.display = n > 0 ? 'inline-flex' : 'none';
          }
        }).catch(function () {});
      }
    }, 15000);
  });
})();
