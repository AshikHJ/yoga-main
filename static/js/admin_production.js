/* KI.AI Production Admin Console Telemetry & Moderation Controller */
(function () {
  'use strict';

  var activeAdminUsers = [];
  var activeAdminPoses = [];
  var activeAdminTeachers = [];
  var activePoseRules = [];
  var adminCsrfToken = '';
  var activityChartRef = null;

  function esc(v) {
    return String(v == null ? '' : v)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  async function ensureAdminCsrf() {
    if (adminCsrfToken) return adminCsrfToken;
    try {
      var r = await fetch('/api/auth/csrf', { credentials: 'same-origin' });
      var d = await r.json();
      if (d && d.csrf_token) adminCsrfToken = d.csrf_token;
    } catch (e) {}
    return adminCsrfToken;
  }

  async function adminApi(path, opts) {
    opts = opts || {};
    var method = (opts.method || 'GET').toUpperCase();
    var headers = {};
    if (opts.body) headers['Content-Type'] = 'application/json';
    if (method !== 'GET' && method !== 'HEAD') {
      var tok = await ensureAdminCsrf();
      if (tok) headers['X-CSRF-Token'] = tok;
    }
    var res = await fetch(path, {
      method: method,
      credentials: 'same-origin',
      headers: Object.keys(headers).length ? headers : undefined,
      body: opts.body ? JSON.stringify(opts.body) : undefined
    });
    var data = await res.json().catch(function () { return {}; });
    if (!res.ok) throw new Error(data.message || ('Request failed (' + res.status + ')'));
    return data;
  }

  function applyAdminIdentity(adminUser) {
    if (!adminUser) return;
    var name = adminUser.name || 'Administrator';
    var roleLbl = adminUser.role_label || 'Administrator';
    var initials = adminUser.initials || name.slice(0, 2).toUpperCase();
    [['admin-sidebar-name', name], ['admin-topbar-name', name],
     ['admin-sidebar-role', roleLbl], ['admin-topbar-role', roleLbl],
     ['admin-sidebar-avatar', initials], ['admin-topbar-avatar', initials]].forEach(function (pair) {
      var el = document.getElementById(pair[0]);
      if (el) el.textContent = pair[1];
    });
  }

  window.toggleSidebar = function () {
    var sb = document.getElementById('admin-sidebar');
    if (!sb) return;
    if (window.innerWidth <= 768) sb.classList.toggle('mobile-open');
    else sb.classList.toggle('collapsed');
  };

  window.switchAdminTab = function (tabId) {
    document.querySelectorAll('.admin-tab-view').forEach(function (el) { el.classList.remove('active'); });
    document.querySelectorAll('.nav-item').forEach(function (el) { el.classList.remove('active'); });
    var target = document.getElementById('tab-' + tabId);
    if (target) target.classList.add('active');
    var nav = Array.from(document.querySelectorAll('.nav-item')).find(function (el) {
      return (el.getAttribute('onclick') || '').indexOf("'" + tabId + "'") >= 0;
    });
    if (nav) nav.classList.add('active');
    var sb = document.getElementById('admin-sidebar');
    if (sb && window.innerWidth <= 768) sb.classList.remove('mobile-open');

    if (tabId === 'teachers') window.loadAdminTeachers();
    if (tabId === 'ai_rules') window.loadAdminPoseRules();
    if (tabId === 'subscriptions') window.loadAdminSubscriptions();
    if (tabId === 'audit_logs') window.loadAdminAuditLogs();
    if (tabId === 'system_health' || tabId === 'security' || tabId === 'notifications' || tabId === 'analytics') {
      window.loadAdminHealthAndSecurity();
    }
  };

  window.loadAdminOverview = async function () {
    try {
      var res = await adminApi('/api/admin/overview');
      if (res.admin_user) applyAdminIdentity(res.admin_user);

      var m = res.overview || {};
      var dbh = res.db_health || {};
      var aip = res.ai_provider || {};
      var backendLabel = (dbh.backend || 'unknown').toUpperCase();

      var topDb = document.getElementById('admin-topbar-db-status');
      if (topDb) {
        topDb.textContent = backendLabel + ' (' + (dbh.ok ? 'Connected' : 'Unavailable') + ') • AI: ' + (aip.state || 'unconfigured');
      }
      var dashBadge = document.getElementById('dash-db-backend-badge');
      if (dashBadge) dashBadge.textContent = backendLabel + ' • ' + (dbh.latency_ms != null ? dbh.latency_ms + 'ms' : '--');

      var badge = document.getElementById('admin-nav-user-badge');
      if (badge) badge.textContent = String(m.total_users || 0);
      var alertBadge = document.getElementById('admin-nav-alert-badge');
      if (alertBadge) alertBadge.textContent = String((m.pending_teachers || 0) + (m.open_reports || 0) + (m.security_alerts || 0));

      var kpiMap = {
        'kpi-total-users': String(m.total_users || 0),
        'kpi-active-today': String(m.approved_teachers || 0) + ' verified',
        'kpi-total-sessions': String(m.total_sessions || 0),
        'kpi-avg-accuracy': (m.global_avg_accuracy != null ? Math.round(m.global_avg_accuracy) + '%' : '--%'),
        'kpi-pending-teachers': String(m.pending_teachers || 0) + ' pending',
        'kpi-open-reports': String(m.open_reports || 0) + ' open',
        'kpi-role-split': (m.customer_count || 0) + ' customers / ' + (m.admin_count || 0) + ' admins',
        'kpi-catalog-split': (m.total_poses || 0) + ' poses / ' + (m.total_pose_rules || 0) + ' rules',
        'kpi-auth-sessions': String(m.active_auth_sessions || 0),
        'kpi-subs-rev': (m.active_pro_subscriptions || 0) + ' active Pro • INR ' + (m.total_revenue_inr || 0),
        'kpi-ai-api': (m.ai_conversations_count || 0) + ' threads / ' + (m.api_usage_count || 0) + ' API logs',
        'kpi-ai-provider': (aip.state || 'unconfigured') + (aip.active_provider ? ' (' + aip.active_provider + ')' : '')
      };
      Object.keys(kpiMap).forEach(function (id) {
        var el = document.getElementById(id);
        if (el) el.textContent = kpiMap[id];
      });

      var topEl = document.getElementById('dash-most-practiced-list');
      if (topEl) {
        var topPoses = res.top_poses || [];
        topEl.innerHTML = topPoses.length
          ? topPoses.map(function (p, i) {
              return '<div style="display:flex;justify-content:space-between;align-items:center;padding:8px 12px;border-radius:8px;background:var(--bg-input);border:1px solid var(--border-subtle);">' +
                '<div><b>#' + (i + 1) + ' ' + esc(p.name) + '</b><div style="font-size:11px;color:var(--text-muted);">' + p.sessions + ' sessions</div></div>' +
                '<span class="badge badge-green">' + Math.round(p.avg_score || 0) + '% Avg</span></div>';
            }).join('')
          : '<div style="color:var(--text-muted);font-size:12.5px;">No practice sessions recorded yet.</div>';
      }

      var attnEl = document.getElementById('dash-attention-poses-list');
      if (attnEl) {
        var attn = res.poses_attention || [];
        attnEl.innerHTML = attn.length
          ? attn.map(function (p) {
              return '<div style="background:var(--bg-input);border:1px solid var(--border-subtle);border-radius:8px;padding:10px;display:flex;align-items:center;justify-content:space-between;">' +
                '<div><div style="font-weight:700;font-size:12.5px;color:#FFF;">' + esc(p.name) + '</div>' +
                '<div style="font-size:10.5px;color:var(--accent-amber);">Avg Score: ' + p.avg_score + '% (' + p.sessions + ' sessions)</div></div>' +
                '<button class="btn btn-secondary" style="font-size:11px;padding:4px 8px;" onclick="switchAdminTab(\'ai_rules\');loadAdminPoseRules(' + p.id + ')">Inspect Rules</button></div>';
            }).join('')
          : '<div style="color:var(--text-muted);font-size:12.5px;">No low-accuracy trends yet (0 recorded practice sessions).</div>';
      }

      var ctxEl = document.getElementById('chart-user-activity');
      if (ctxEl && typeof Chart !== 'undefined') {
        if (activityChartRef) { try { activityChartRef.destroy(); } catch (e) {} }
        var activity = (m.daily_activity || []).slice(-14);
        activityChartRef = new Chart(ctxEl.getContext('2d'), {
          type: 'line',
          data: {
            labels: activity.length ? activity.map(function (a) { return a.activity_date; }) : ['No activity yet'],
            datasets: [{
              label: 'Sessions',
              data: activity.length ? activity.map(function (a) { return a.sessions || a.sessions_count || 0; }) : [0],
              borderColor: '#10B981',
              backgroundColor: 'rgba(16,185,129,0.14)',
              fill: true,
              tension: 0.35
            }]
          },
          options: { responsive: true, plugins: { legend: { display: false } } }
        });
      }
    } catch (e) {}
  };

  window.loadAdminUsers = async function () {
    try {
      var res = await adminApi('/api/admin/users');
      activeAdminUsers = res.users || [];
      window.renderUsersTable();
    } catch (e) {}
  };

  window.filterUsersTable = function () { window.renderUsersTable(); };

  window.renderUsersTable = function () {
    var tbody = document.getElementById('admin-users-tbody');
    if (!tbody) return;
    var q = (document.getElementById('user-search-input')?.value || '').trim().toLowerCase();
    var stFilter = document.getElementById('user-status-filter')?.value || 'all';
    var expFilter = document.getElementById('user-exp-filter')?.value || 'all';
    var goalFilter = document.getElementById('user-goal-filter')?.value || 'all';

    var filtered = activeAdminUsers.filter(function (u) {
      var suspended = !!u.is_suspended;
      var statusLabel = suspended ? 'Suspended' : 'Active';
      if (q && !(u.name || '').toLowerCase().includes(q) && !(u.email || '').toLowerCase().includes(q)) return false;
      if (stFilter !== 'all' && statusLabel !== stFilter) return false;
      if (expFilter !== 'all' && (u.experience || 'Beginner') !== expFilter) return false;
      if (goalFilter !== 'all' && (u.goal || 'General Fitness') !== goalFilter) return false;
      return true;
    });

    tbody.innerHTML = filtered.length
      ? filtered.map(function (u) {
          var suspended = !!u.is_suspended;
          return '<tr>' +
            '<td><strong>' + esc(u.name) + '</strong><div style="font-size:11px;color:var(--text-muted);">' + esc(u.email) + '</div></td>' +
            '<td><span class="badge ' + (u.is_admin ? 'badge-blue' : '') + '">' + esc(u.role || 'customer') + '</span></td>' +
            '<td>' + esc(u.experience || 'Beginner') + '</td>' +
            '<td>' + esc(u.goal || 'General Fitness') + '</td>' +
            '<td><span class="badge ' + (suspended ? 'badge-red' : 'badge-green') + '">' + (suspended ? 'Suspended' : 'Active') + '</span></td>' +
            '<td>' + (u.is_admin ? '<span style="font-size:11px;color:var(--text-muted);">Protected</span>' : '<button class="btn btn-secondary" style="padding:4px 10px;font-size:11px;" onclick="toggleUserSuspend(' + u.id + ',' + (!suspended) + ')">' + (suspended ? 'Unsuspend' : 'Suspend') + '</button>') + '</td>' +
            '</tr>';
        }).join('')
      : '<tr><td colspan="6" style="color:var(--text-muted);text-align:center;">No matching users.</td></tr>';
  };

  window.exportUsersCSV = function () {
    var rows = [['ID', 'Name', 'Email', 'Role', 'Experience', 'Goal', 'Suspended']];
    activeAdminUsers.forEach(function (u) {
      rows.push([u.id, u.name, u.email, u.role, u.experience, u.goal, u.is_suspended ? 'yes' : 'no']);
    });
    var csv = rows.map(function (r) {
      return r.map(function (c) { return '"' + String(c == null ? '' : c).replace(/"/g, '""') + '"'; }).join(',');
    }).join('\n');
    var blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    var a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'ki_ai_users.csv';
    a.click();
  };

  window.toggleUserSuspend = async function (uid, suspendFlag) {
    if (!confirm((suspendFlag ? 'Suspend user #' : 'Restore access for user #') + uid + '?')) return;
    var reason = suspendFlag ? (prompt('Reason for suspension:', 'Policy violation') || 'Suspended by admin') : 'Access restored by admin';
    try {
      await adminApi('/api/admin/users/' + uid + '/suspend', { method: 'POST', body: { suspend: suspendFlag, reason: reason } });
      await window.loadAdminUsers();
      await window.loadAdminOverview();
    } catch (e) { alert(e.message); }
  };

  window.loadAdminTeachers = async function () {
    try {
      var [tRes, rRes] = await Promise.all([
        adminApi('/api/admin/teachers'),
        adminApi('/api/admin/reports')
      ]);
      activeAdminTeachers = tRes.teachers || [];
      var tbody = document.getElementById('admin-teachers-tbody');
      if (tbody) {
        tbody.innerHTML = activeAdminTeachers.length
          ? activeAdminTeachers.map(function (t) {
              var certLink = t.has_private_cert ? '<a class="btn btn-secondary" style="padding:4px 8px;font-size:11px;" href="/api/teachers/' + t.id + '/certification" target="_blank">Cert File</a>' : '';
              return '<tr>' +
                '<td><strong>' + esc(t.full_name) + '</strong><div style="font-size:11px;color:var(--text-muted);">' + esc(t.location || 'Remote') + ' • ' + esc(t.languages || '') + '</div></td>' +
                '<td>' + esc(t.specialization) + ' (' + (t.years_experience || 0) + 'y)</td>' +
                '<td>' + esc(t.qualifications) + '</td>' +
                '<td><span class="badge">' + esc(t.verification_status) + '</span></td>' +
                '<td style="display:flex;gap:6px;flex-wrap:wrap;">' +
                  certLink +
                  '<button class="btn btn-primary" style="padding:4px 9px;font-size:11px;" onclick="moderateTeacher(' + t.id + ',\'approved\')">Approve</button>' +
                  '<button class="btn btn-secondary" style="padding:4px 9px;font-size:11px;" onclick="moderateTeacher(' + t.id + ',\'changes_requested\')">Request Changes</button>' +
                  '<button class="btn btn-secondary" style="padding:4px 9px;font-size:11px;" onclick="moderateTeacher(' + t.id + ',\'rejected\')">Reject</button>' +
                  '<button class="btn btn-danger" style="padding:4px 9px;font-size:11px;" onclick="moderateTeacher(' + t.id + ',\'suspended\')">Suspend</button>' +
                '</td></tr>';
            }).join('')
          : '<tr><td colspan="5" style="color:var(--text-muted);text-align:center;">No yoga teacher applications submitted yet.</td></tr>';
      }

      var rBody = document.getElementById('admin-reports-tbody');
      if (rBody) {
        var reps = rRes.reports || [];
        rBody.innerHTML = reps.length
          ? reps.map(function (r) {
              return '<tr>' +
                '<td>' + esc(r.reporter_name) + ' -> ' + esc(r.reported_name) + '</td>' +
                '<td>' + esc(r.reason) + '</td>' +
                '<td><span class="badge">' + esc(r.status) + '</span></td>' +
                '<td><button class="btn btn-secondary" style="padding:4px 9px;font-size:11px;" onclick="resolveConvReport(' + r.id + ')">Resolve</button></td></tr>';
            }).join('')
          : '<tr><td colspan="4" style="color:var(--text-muted);text-align:center;">No reported conversations.</td></tr>';
      }
    } catch (e) {}
  };

  window.moderateTeacher = async function (tid, decision) {
    var notes = prompt('Verification note for instructor (' + decision + '):', decision === 'approved' ? 'Credentials verified.' : '');
    if (notes === null) return;
    try {
      await adminApi('/api/admin/teachers/' + tid + '/verify', { method: 'POST', body: { status: decision, reason: notes } });
      await window.loadAdminTeachers();
      await window.loadAdminOverview();
    } catch (e) { alert(e.message); }
  };

  window.resolveConvReport = async function (rid) {
    try {
      await adminApi('/api/admin/reports/' + rid + '/resolve', { method: 'POST', body: { status: 'resolved', admin_notes: 'Reviewed by admin' } });
      await window.loadAdminTeachers();
      await window.loadAdminOverview();
    } catch (e) {}
  };

  window.loadAdminPoses = async function () {
    try {
      var res = await adminApi('/api/poses');
      activeAdminPoses = Array.isArray(res) ? res : (res.poses || []);
      window.renderPosesTable();
      var sel = document.getElementById('rule-pose-select');
      if (sel && activeAdminPoses.length) {
        var prev = sel.value;
        sel.innerHTML = activeAdminPoses.map(function (p) {
          return '<option value="' + p.id + '">' + esc(p.name) + ' (' + (p.rules ? p.rules.length : 0) + ' rules)</option>';
        }).join('');
        if (prev && activeAdminPoses.some(function (p) { return String(p.id) === String(prev); })) sel.value = prev;
      }
    } catch (e) {}
  };

  window.filterPosesTable = function () { window.renderPosesTable(); };

  window.renderPosesTable = function () {
    var tbody = document.getElementById('admin-poses-tbody');
    if (!tbody) return;
    var q = (document.getElementById('pose-search-input')?.value || '').trim().toLowerCase();
    var diffFilter = document.getElementById('pose-diff-filter')?.value || 'all';
    var filtered = activeAdminPoses.filter(function (p) {
      if (q && !(p.name || '').toLowerCase().includes(q) && !(p.sanskrit_name || '').toLowerCase().includes(q)) return false;
      if (diffFilter !== 'all' && (p.difficulty || '') !== diffFilter) return false;
      return true;
    });
    tbody.innerHTML = filtered.map(function (p) {
      var wp = p.photo_webp_path ? (String(p.photo_webp_path).charAt(0) === '/' ? p.photo_webp_path : '/' + p.photo_webp_path) : '';
      var imgHtml = wp ? '<img src="' + esc(wp) + '" alt="' + esc(p.name) + '" style="width:48px;height:36px;object-fit:cover;border-radius:6px;">' : '<span style="font-size:11px;color:var(--text-muted);">No WebP</span>';
      return '<tr>' +
        '<td>' + imgHtml + '</td>' +
        '<td><strong>' + esc(p.name) + '</strong><div style="font-size:11px;color:var(--text-muted);">' + esc(p.sanskrit_name || '') + '</div></td>' +
        '<td>' + esc(p.difficulty) + '</td>' +
        '<td>' + esc(p.goal) + '</td>' +
        '<td>' + (p.rules ? p.rules.length : 0) + ' rules</td>' +
        '<td><input type="file" accept=".jpg,.jpeg,.png,.webp" style="max-width:170px;font-size:11px;" onchange="uploadAdminPosePhoto(' + p.id + ', this.files[0])"></td>' +
        '</tr>';
    }).join('');
  };

  window.uploadAdminPosePhoto = async function (poseId, file) {
    if (!file) return;
    var fd = new FormData();
    fd.append('file', file);
    try {
      var tok = await ensureAdminCsrf();
      var r = await fetch('/api/admin/poses/' + poseId + '/photo', {
        method: 'POST',
        credentials: 'same-origin',
        headers: tok ? { 'X-CSRF-Token': tok } : undefined,
        body: fd
      });
      var d = await r.json();
      if (!r.ok) throw new Error(d.message || 'Upload failed');
      await window.loadAdminPoses();
    } catch (e) { alert(e.message); }
  };

  window.loadAdminPoseRules = async function (explicitPoseId) {
    if (!activeAdminPoses.length) await window.loadAdminPoses();
    var sel = document.getElementById('rule-pose-select');
    if (explicitPoseId && sel) sel.value = String(explicitPoseId);
    var pid = Number((sel && sel.value) || (activeAdminPoses[0] && activeAdminPoses[0].id) || 1);
    var pose = activeAdminPoses.find(function (p) { return Number(p.id) === pid; });
    activePoseRules = pose && Array.isArray(pose.rules) ? pose.rules.map(function (r) { return Object.assign({}, r); }) : [];

    var badge = document.getElementById('rule-pose-count-badge');
    if (badge) badge.textContent = activePoseRules.length + ' rules';

    var box = document.getElementById('admin-pose-rules-editor');
    if (!box) return;
    box.innerHTML = activePoseRules.length
      ? activePoseRules.map(function (r, idx) {
          return '<div style="display:grid;grid-template-columns:1.2fr 90px 90px 90px 2fr;gap:8px;align-items:center;padding:10px;border-radius:8px;background:var(--bg-input);">' +
            '<div><strong style="font-size:12.5px;">' + esc(r.joint_name) + '</strong></div>' +
            '<div><label style="font-size:10px;color:var(--text-muted);display:block;">Target</label><input type="number" step="0.5" class="input-field" style="width:100%;" data-rule-idx="' + idx + '" data-field="target_angle" value="' + esc(r.target_angle) + '"></div>' +
            '<div><label style="font-size:10px;color:var(--text-muted);display:block;">Tol (±)</label><input type="number" step="0.5" class="input-field" style="width:100%;" data-rule-idx="' + idx + '" data-field="tolerance" value="' + esc(r.tolerance) + '"></div>' +
            '<div><label style="font-size:10px;color:var(--text-muted);display:block;">Weight</label><input type="number" step="1" class="input-field" style="width:100%;" data-rule-idx="' + idx + '" data-field="weight" value="' + esc(r.weight) + '"></div>' +
            '<div><label style="font-size:10px;color:var(--text-muted);display:block;">Cue</label><input type="text" class="input-field" style="width:100%;" data-rule-idx="' + idx + '" data-field="feedback_message" value="' + esc(r.feedback_message || '') + '"></div>' +
          '</div>';
        }).join('')
      : '<div style="color:var(--text-muted);font-size:12.5px;">No rules found for this pose.</div>';
  };

  window.saveActivePoseRules = async function () {
    var sel = document.getElementById('rule-pose-select');
    var pid = Number((sel && sel.value) || 0);
    if (!pid) return;
    document.querySelectorAll('#admin-pose-rules-editor [data-rule-idx]').forEach(function (inp) {
      var idx = Number(inp.dataset.ruleIdx);
      var fld = inp.dataset.field;
      if (activePoseRules[idx]) {
        activePoseRules[idx][fld] = fld === 'feedback_message' ? inp.value : Number(inp.value);
      }
    });
    try {
      await adminApi('/api/admin/poses/' + pid + '/rules', { method: 'POST', body: { rules: activePoseRules } });
      await window.loadAdminPoses();
      await window.loadAdminPoseRules(pid);
    } catch (e) { alert(e.message); }
  };

  window.loadAdminSubscriptions = async function () {
    try {
      var res = await adminApi('/api/admin/subscriptions');
      var sBody = document.getElementById('admin-subs-tbody');
      if (sBody) {
        var subs = res.subscriptions || [];
        sBody.innerHTML = subs.length
          ? subs.map(function (s) {
              return '<tr><td>' + esc(s.user_name) + ' (' + esc(s.user_email) + ')</td><td>' + esc(s.plan) + '</td><td><span class="badge">' + esc(s.status) + '</span></td><td>' + esc(s.provider) + '</td><td><button class="btn btn-secondary" style="padding:4px 8px;font-size:11px;" onclick="cancelAdminSub(' + s.id + ')">Cancel</button></td></tr>';
            }).join('')
          : '<tr><td colspan="5" style="color:var(--text-muted);text-align:center;">No subscriptions recorded.</td></tr>';
      }
      var pBody = document.getElementById('admin-payments-tbody');
      if (pBody) {
        var pays = res.payments || [];
        pBody.innerHTML = pays.length
          ? pays.map(function (p) {
              return '<tr><td>' + esc(p.user_name) + '</td><td><code>' + esc(p.order_id) + '</code></td><td>INR ' + ((Number(p.amount || 0) / 100).toFixed(2)) + '</td><td><span class="badge">' + esc(p.status) + '</span></td><td>' + esc(p.created_at) + '</td></tr>';
            }).join('')
          : '<tr><td colspan="5" style="color:var(--text-muted);text-align:center;">No payments recorded.</td></tr>';
      }
    } catch (e) {}
  };

  window.cancelAdminSub = async function (subId) {
    if (!confirm('Cancel subscription #' + subId + '?')) return;
    try {
      await adminApi('/api/admin/subscriptions/' + subId + '/cancel', { method: 'POST', body: {} });
      await window.loadAdminSubscriptions();
      await window.loadAdminOverview();
    } catch (e) { alert(e.message); }
  };

  window.loadAdminAuditLogs = async function () {
    try {
      var res = await adminApi('/api/admin/audit-logs');
      var tbody = document.getElementById('admin-audit-tbody');
      if (!tbody) return;
      var logs = res.logs || [];
      tbody.innerHTML = logs.length
        ? logs.map(function (l) {
            return '<tr><td>' + esc(l.created_at) + '</td><td>' + esc(l.actor_role) + ' #' + (l.actor_id || 0) + '</td><td>' + esc(l.action) + '</td><td>' + esc(l.target_type) + ' ' + esc(l.target_id) + '</td></tr>';
          }).join('')
        : '<tr><td colspan="4" style="color:var(--text-muted);text-align:center;">No audit entries yet.</td></tr>';
    } catch (e) {}
  };

  window.loadAdminHealthAndSecurity = async function () {
    try {
      var [hRes, sRes, uRes, sessRes] = await Promise.all([
        adminApi('/api/admin/health'),
        adminApi('/api/admin/security-events'),
        adminApi('/api/admin/api-usage'),
        adminApi('/api/admin/sessions')
      ]);
      var tel = hRes.server_telemetry || {};
      var dbh = hRes.database || {};
      var aip = hRes.ai_provider || {};
      var backendName = (dbh.backend || 'unknown').toUpperCase();

      var cpuVal = document.getElementById('telemetry-cpu-val');
      if (cpuVal) cpuVal.textContent = tel.process_cpu_percent !== 'unavailable' && tel.process_cpu_percent != null ? (tel.process_cpu_percent + '%') : 'unavailable';
      var cpuSub = document.getElementById('telemetry-cpu-sub');
      if (cpuSub) cpuSub.textContent = 'Server PID ' + (tel.pid || '--') + ' • ' + (tel.cpu_cores || '--') + ' OS cores (process scope)';

      var memVal = document.getElementById('telemetry-mem-val');
      if (memVal) memVal.textContent = tel.process_rss_mb != null ? (tel.process_rss_mb + ' MB') : 'unavailable';
      var memSub = document.getElementById('telemetry-mem-sub');
      if (memSub) memSub.textContent = 'Python ' + (tel.python_version || '--') + ' worker RSS';

      var dbVal = document.getElementById('telemetry-db-val');
      if (dbVal) dbVal.textContent = (dbh.ok ? 'Healthy' : 'Degraded') + (dbh.latency_ms != null ? ' (' + dbh.latency_ms + ' ms)' : '');
      var dbSub = document.getElementById('telemetry-db-sub');
      if (dbSub) dbSub.textContent = backendName + ' • ' + (hRes.migrations ? hRes.migrations.length : 0) + ' migrations applied';

      var chk = document.getElementById('admin-subsystem-checklist');
      if (chk) {
        chk.innerHTML =
          '<div style="background:var(--bg-input);padding:12px;border-radius:8px;display:flex;justify-content:space-between;align-items:center;"><span>' + esc(backendName) + ' Engine</span><span class="badge ' + (dbh.ok ? 'badge-green' : 'badge-red') + '">' + (dbh.ok ? 'Connected' : 'Error') + '</span></div>' +
          '<div style="background:var(--bg-input);padding:12px;border-radius:8px;display:flex;justify-content:space-between;align-items:center;"><span>KIKI AI Provider</span><span class="badge">' + esc(aip.state || 'unconfigured') + '</span></div>' +
          '<div style="background:var(--bg-input);padding:12px;border-radius:8px;display:flex;justify-content:space-between;align-items:center;"><span>Posture Rules Engine</span><span class="badge badge-green">Loaded</span></div>' +
          '<div style="background:var(--bg-input);padding:12px;border-radius:8px;display:flex;justify-content:space-between;align-items:center;"><span>Camera Privacy Policy</span><span class="badge badge-green">Browser On-Device</span></div>';
      }

      var hBox = document.getElementById('admin-health-live-box');
      if (hBox) {
        hBox.innerHTML = '<div><b>Database:</b> ' + esc(backendName) + ' (' + (dbh.ok ? 'Healthy' : 'Degraded') + ', ' + (dbh.latency_ms || 0) + ' ms)</div>' +
          '<div><b>AI Provider:</b> ' + esc(aip.state || 'unconfigured') + (aip.active_provider ? ' (' + esc(aip.active_provider) + ')' : '') + '</div>' +
          '<div><b>Migrations Applied:</b> ' + (hRes.migrations ? hRes.migrations.length : 0) + '</div>';
      }

      var evs = sRes.events || [];
      var notifHtml = evs.slice(0, 20).map(function (ev) {
        return '<div style="font-size:12px;padding:8px 0;border-bottom:1px solid var(--border-subtle);display:flex;justify-content:space-between;gap:10px;"><span><b>' + esc(ev.event_type) + '</b> (' + esc(ev.severity) + ') ' + esc(ev.endpoint || '') + '</span><span style="color:var(--text-muted);">' + esc(ev.created_at) + '</span></div>';
      }).join('') || '<div style="color:var(--text-muted);font-size:12px;">No security events recorded yet.</div>';
      var sBox = document.getElementById('admin-security-events-box');
      if (sBox) sBox.innerHTML = notifHtml;
      var nBox = document.getElementById('admin-notifications-list');
      if (nBox) nBox.innerHTML = notifHtml;

      var sum = uRes.summary || [];
      var sumHtml = sum.slice(0, 20).map(function (row) {
        return '<div style="font-size:12px;padding:6px 0;border-bottom:1px solid var(--border-subtle);display:flex;justify-content:space-between;"><span><b>' + esc(row.method) + '</b> ' + esc(row.endpoint) + '</span><span>' + row.calls + ' calls • avg ' + row.avg_latency_ms + ' ms • ' + (row.error_count || 0) + ' errors</span></div>';
      }).join('') || '<div style="color:var(--text-muted);font-size:12px;">No API traffic recorded yet.</div>';
      var uBox = document.getElementById('admin-api-usage-box');
      if (uBox) uBox.innerHTML = sumHtml;
      var uSum = document.getElementById('admin-api-usage-summary-box');
      if (uSum) uSum.innerHTML = sumHtml;

      var sessEl = document.getElementById('admin-active-sessions-list');
      if (sessEl) {
        var sess = sessRes.sessions || [];
        sessEl.innerHTML = sess.length
          ? sess.map(function (s) {
              return '<div style="background:var(--bg-input);padding:10px;border-radius:8px;display:flex;justify-content:space-between;align-items:center;">' +
                '<div><div style="font-size:12px;font-weight:700;color:#FFF;">' + esc(s.user_name) + ' • ' + esc(s.device_name) + '</div>' +
                '<div style="font-size:10.5px;color:var(--text-muted);">Expires: ' + esc(s.expires_at) + (s.remember_me ? ' • Remember Me' : '') + '</div></div>' +
                '<span class="badge ' + (s.is_current ? 'badge-green' : '') + '">' + (s.is_current ? 'Current' : 'Active') + '</span></div>';
            }).join('')
          : '<div style="color:var(--text-muted);font-size:12px;">No persistent auth_sessions rows currently active.</div>';
      }
    } catch (e) {}
  };

  window.revokeOtherAdminSessions = async function () {
    if (!confirm('Revoke all other active sessions for your administrator account?')) return;
    try {
      var res = await adminApi('/api/admin/sessions/revoke-others', { method: 'POST', body: {} });
      alert('Revoked ' + (res.revoked_count || 0) + ' session(s).');
      await window.loadAdminHealthAndSecurity();
    } catch (e) { alert(e.message); }
  };

  window.showAddPoseModal = function () {
    var container = document.getElementById('admin-modal-container');
    if (!container) return;
    container.innerHTML =
      '<div class="modal-backdrop" style="position:fixed;inset:0;background:rgba(0,0,0,0.7);display:flex;align-items:center;justify-content:center;z-index:999;">' +
        '<div class="card" style="max-width:460px;width:92%;padding:24px;">' +
          '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:14px;"><h3>Add Yoga Pose</h3><button class="btn btn-secondary" onclick="closeAdminModal()" aria-label="Close">Close</button></div>' +
          '<input id="new-pose-name" class="input-field" style="width:100%;margin-bottom:10px;" placeholder="Pose Name (e.g., Garudasana)">' +
          '<select id="new-pose-diff" class="input-field" style="width:100%;margin-bottom:10px;"><option>Beginner</option><option>Intermediate</option><option>Advanced</option></select>' +
          '<input id="new-pose-goal" class="input-field" style="width:100%;margin-bottom:10px;" placeholder="Primary Goal (e.g., Balance)">' +
          '<textarea id="new-pose-desc" class="input-field" style="width:100%;margin-bottom:12px;" placeholder="Description"></textarea>' +
          '<button class="btn btn-primary" style="width:100%;" onclick="saveNewPose()">Create Pose</button>' +
        '</div></div>';
  };

  window.closeAdminModal = function () {
    var c = document.getElementById('admin-modal-container');
    if (c) c.innerHTML = '';
  };

  window.saveNewPose = async function () {
    var name = (document.getElementById('new-pose-name')?.value || '').trim();
    if (!name) return alert('Pose name is required.');
    try {
      await adminApi('/api/admin/poses', {
        method: 'POST',
        body: {
          name: name,
          difficulty: document.getElementById('new-pose-diff')?.value || 'Beginner',
          goal: document.getElementById('new-pose-goal')?.value || 'General Fitness',
          description: document.getElementById('new-pose-desc')?.value || ''
        }
      });
      window.closeAdminModal();
      await window.loadAdminPoses();
      await window.loadAdminOverview();
    } catch (e) { alert(e.message); }
  };

  window.exportQuickReport = function () {
    window.exportUsersCSV();
  };

  document.addEventListener('DOMContentLoaded', async function () {
    ensureAdminCsrf();
    await window.loadAdminOverview();
    window.loadAdminPoses();
    window.loadAdminUsers();
    window.loadAdminTeachers();
  });
})();
