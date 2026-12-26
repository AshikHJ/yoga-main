/* KI.AI Production Admin Console Telemetry & Moderation Controller */
(function () {
  'use strict';

  var activeAdminUsers = [];
  var activeAdminPoses = [];
  var activeAdminTeachers = [];

  function esc(v) {
    return String(v == null ? '' : v)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  async function adminApi(path, opts) {
    opts = opts || {};
    var res = await fetch(path, {
      method: opts.method || 'GET',
      credentials: 'same-origin',
      headers: opts.body ? { 'Content-Type': 'application/json' } : undefined,
      body: opts.body ? JSON.stringify(opts.body) : undefined
    });
    var data = await res.json().catch(function () { return {}; });
    if (!res.ok) throw new Error(data.message || ('Request failed (' + res.status + ')'));
    return data;
  }

  window.toggleSidebar = function () {
    var sb = document.getElementById('admin-sidebar');
    if (sb) sb.classList.toggle('collapsed');
  };

  window.switchAdminTab = function (tabId) {
    document.querySelectorAll('.admin-tab-view').forEach(function (el) { el.classList.remove('active'); });
    document.querySelectorAll('.nav-item').forEach(function (el) { el.classList.remove('active'); });
    var target = document.getElementById('tab-' + tabId);
    if (target) target.classList.add('active');
    var nav = Array.from(document.querySelectorAll('.nav-item')).find(function (el) {
      return (el.getAttribute('onclick') || '').indexOf(tabId) >= 0;
    });
    if (nav) nav.classList.add('active');

    if (tabId === 'teachers') window.loadAdminTeachers();
    if (tabId === 'audit_logs') window.loadAdminAuditLogs();
    if (tabId === 'system_health' || tabId === 'security') window.loadAdminHealthAndSecurity();
  };

  window.loadAdminOverview = async function () {
    try {
      var res = await adminApi('/api/admin/overview');
      var m = res.overview || res.metrics || {};
      var badge = document.getElementById('admin-nav-user-badge');
      if (badge) badge.textContent = String(m.total_users || 0);

      var kpiMap = {
        'kpi-total-users': String(m.total_users || 0),
        'kpi-active-today': String(m.approved_teachers || 0) + ' verified',
        'kpi-total-sessions': String(m.total_sessions || 0),
        'kpi-avg-accuracy': (m.global_avg_accuracy != null ? Math.round(m.global_avg_accuracy) + '%' : '--%'),
        'kpi-pending-teachers': String(m.pending_teachers || 0) + ' pending',
        'kpi-open-reports': String(m.open_reports || 0) + ' open'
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
                '<span class="badge badge-green">' + Math.round(p.avg_score || 0) + '% Acc</span></div>';
            }).join('')
          : '<div style="color:var(--text-muted);font-size:12.5px;">No practice sessions recorded yet.</div>';
      }

      var ctxEl = document.getElementById('chart-user-activity');
      if (ctxEl && typeof Chart !== 'undefined') {
        var activity = (m.daily_activity || res.daily_activity || []).slice(-14);
        new Chart(ctxEl.getContext('2d'), {
          type: 'line',
          data: {
            labels: activity.map(function (a) { return a.activity_date; }),
            datasets: [{
              label: 'Sessions',
              data: activity.map(function (a) { return a.sessions || a.sessions_count || 0; }),
              borderColor: '#3B82F6',
              backgroundColor: 'rgba(59,130,246,0.15)',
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
    var filtered = activeAdminUsers.filter(function (u) {
      return !q || (u.name || '').toLowerCase().includes(q) || (u.email || '').toLowerCase().includes(q);
    });
    tbody.innerHTML = filtered.length
      ? filtered.map(function (u) {
          var suspended = !!u.is_suspended;
          return '<tr>' +
            '<td><strong>' + esc(u.name) + '</strong><div style="font-size:11px;color:var(--text-muted);">' + esc(u.email) + '</div></td>' +
            '<td>' + esc(u.experience || 'Beginner') + '</td>' +
            '<td>' + esc(u.goal || 'General Fitness') + '</td>' +
            '<td>' + (u.session_count || 0) + '</td>' +
            '<td><span class="badge ' + (suspended ? 'badge-red' : 'badge-green') + '">' + (suspended ? 'Suspended' : 'Active') + '</span></td>' +
            '<td><button class="btn btn-secondary" style="padding:4px 10px;font-size:11px;" onclick="toggleUserSuspend(' + u.id + ',' + (!suspended) + ')">' + (suspended ? 'Unsuspend' : 'Suspend') + '</button></td>' +
            '</tr>';
        }).join('')
      : '<tr><td colspan="6" style="color:var(--text-muted);text-align:center;">No matching users.</td></tr>';
  };

  window.toggleUserSuspend = async function (uid, suspendFlag) {
    var reason = suspendFlag ? (prompt('Reason for suspension:', 'Policy violation') || 'Suspended by admin') : '';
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
              return '<tr>' +
                '<td><strong>' + esc(t.full_name) + '</strong><div style="font-size:11px;color:var(--text-muted);">' + esc(t.location) + ' • ' + esc(t.languages) + '</div></td>' +
                '<td>' + esc(t.specialization) + ' (' + t.years_experience + 'y)</td>' +
                '<td>' + esc(t.qualifications) + '</td>' +
                '<td><span class="badge">' + esc(t.verification_status) + '</span></td>' +
                '<td style="display:flex;gap:6px;flex-wrap:wrap;">' +
                  '<button class="btn btn-primary" style="padding:4px 9px;font-size:11px;" onclick="moderateTeacher(' + t.id + ',\'approved\')">Approve</button>' +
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
                '<td>' + esc(r.reporter_name) + ' → ' + esc(r.reported_name) + '</td>' +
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
    } catch (e) {}
  };

  window.loadAdminPoses = async function () {
    try {
      var res = await adminApi('/api/poses');
      activeAdminPoses = Array.isArray(res) ? res : (res.poses || []);
      window.renderPosesTable();
    } catch (e) {}
  };

  window.filterPosesTable = function () { window.renderPosesTable(); };

  window.renderPosesTable = function () {
    var tbody = document.getElementById('admin-poses-tbody');
    if (!tbody) return;
    var q = (document.getElementById('pose-search-input')?.value || '').trim().toLowerCase();
    var filtered = activeAdminPoses.filter(function (p) {
      return !q || (p.name || '').toLowerCase().includes(q);
    });
    tbody.innerHTML = filtered.map(function (p) {
      return '<tr>' +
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
      var r = await fetch('/api/admin/poses/' + poseId + '/photo', { method: 'POST', credentials: 'same-origin', body: fd });
      var d = await r.json();
      if (!r.ok) throw new Error(d.message || 'Upload failed');
      alert('Reference photo uploaded and optimized to WebP: ' + d.image_url);
      await window.loadAdminPoses();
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
      var [hRes, sRes, uRes] = await Promise.all([
        adminApi('/api/admin/health'),
        adminApi('/api/admin/security-events'),
        adminApi('/api/admin/api-usage')
      ]);
      var hBox = document.getElementById('admin-health-live-box');
      if (hBox) {
        hBox.innerHTML = '<div><b>Database:</b> ' + esc(hRes.database?.backend) + ' (' + (hRes.database?.ok ? 'Healthy' : 'Degraded') + ')</div>' +
          '<div><b>AI Provider:</b> ' + esc(hRes.ai_provider?.active_provider || 'offline') + '</div>' +
          '<div><b>Migrations Applied:</b> ' + (hRes.migrations ? hRes.migrations.length : 0) + '</div>';
      }
      var sBox = document.getElementById('admin-security-events-box');
      if (sBox) {
        var evs = sRes.events || [];
        sBox.innerHTML = evs.slice(0, 15).map(function (ev) {
          return '<div style="font-size:12px;padding:6px 0;border-bottom:1px solid var(--border-subtle);"><b>' + esc(ev.event_type) + '</b> (' + esc(ev.severity) + ') — ' + esc(ev.created_at) + '</div>';
        }).join('') || '<div style="color:var(--text-muted);font-size:12px;">No security events recorded.</div>';
      }
      var uBox = document.getElementById('admin-api-usage-box');
      if (uBox) {
        var sum = uRes.summary || [];
        uBox.innerHTML = sum.slice(0, 10).map(function (row) {
          return '<div style="font-size:12px;padding:5px 0;border-bottom:1px solid var(--border-subtle);">' + esc(row.method) + ' ' + esc(row.endpoint) + ' — ' + row.calls + ' calls (avg ' + row.avg_latency_ms + 'ms)</div>';
        }).join('') || '<div style="color:var(--text-muted);font-size:12px;">No API traffic recorded yet.</div>';
      }
    } catch (e) {}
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
    } catch (e) { alert(e.message); }
  };

  window.exportQuickReport = function () {
    window.loadAdminOverview();
  };

  document.addEventListener('DOMContentLoaded', function () {
    window.loadAdminOverview();
    window.loadAdminUsers();
    window.loadAdminPoses();
    window.loadAdminTeachers();
  });
})();
