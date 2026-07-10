_COMMON_CSS = """
  :root {
    --bg: #0d1014;
    --panel: #161b22;
    --panel-2: #1e2530;
    --line: #2a3441;
    --text: #edf0ed;
    --muted: #7a8fa0;
    --accent: #6ee7b7;
    --accent-dim: rgba(110,231,183,.12);
    --danger: #f87171;
    --danger-dim: rgba(248,113,113,.1);
    --warn: #fbbf24;
    --warn-dim: rgba(251,191,36,.12);
    --radius: 10px;
    --radius-sm: 7px;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; min-height: 100vh;
    background: var(--bg);
    color: var(--text);
    font-family: "Aptos","Segoe UI",sans-serif;
  }
  button, input, select, textarea { font: inherit; }
  .btn {
    display: inline-flex; align-items: center; justify-content: center;
    height: 38px; padding: 0 14px; cursor: pointer; font-weight: 600;
    border-radius: var(--radius-sm); border: 1px solid var(--accent);
    background: transparent; color: var(--accent);
    transition: background .15s;
  }
  .btn:hover { background: var(--accent-dim); }
  .btn:disabled { opacity: .5; cursor: not-allowed; }
  .btn.danger { border-color: var(--danger); color: var(--danger); }
  .btn.danger:hover { background: var(--danger-dim); }
  .btn.warn { border-color: var(--warn); color: var(--warn); }
  .btn.warn:hover { background: var(--warn-dim); }
  .btn.solid { background: var(--accent); color: #081a11; border-color: var(--accent); }
  .btn.solid:hover { background: #5dd4a6; border-color: #5dd4a6; }
  .field {
    height: 38px; padding: 0 12px;
    background: #0a0d10; border: 1px solid var(--line);
    color: var(--text); border-radius: var(--radius-sm); outline: none;
  }
  .field:focus { border-color: var(--accent); }
  .badge {
    display: inline-block; padding: 3px 9px; font-size: 12px;
    border-radius: 999px; white-space: nowrap; font-weight: 600;
    border: 1px solid var(--line); color: var(--text);
  }
  .badge.green { border-color: var(--accent); color: var(--accent); }
  .badge.warn { border-color: var(--warn); color: var(--warn); background: var(--warn-dim); }
  .badge.red { border-color: var(--danger); color: var(--danger); }
  .muted { color: var(--muted); font-size: 12px; }
"""

_AUTH_JS = """
  function getRole() {
    const role = sessionStorage.getItem('admin_role');
    return role === 'support' || role === 'broadcast' ? role : null;
  }
  async function logout() {
    sessionStorage.removeItem('admin_role');
    try { await fetch('/admin/logout', { method: 'POST' }); } catch {}
    window.location.href = '/admin/login';
  }
  function authHeaders() { return {}; }
  function handleAuthError(res) {
    if (res.status === 401 || res.status === 403) { logout(); return true; }
    return false;
  }
"""


def render_login_page() -> str:
    return f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Вход — Admin Panel</title>
  <style>
    {_COMMON_CSS}
    body {{ display: flex; align-items: center; justify-content: center; }}
    .card {{
      width: 360px; background: var(--panel);
      border: 1px solid var(--line); border-radius: var(--radius);
      padding: 36px 32px;
    }}
    .logo {{ font-size: 22px; font-weight: 800; letter-spacing: -.5px; margin-bottom: 28px; }}
    .logo span {{ color: var(--accent); }}
    .form-group {{ margin-bottom: 16px; }}
    label {{ display: block; font-size: 13px; color: var(--muted); margin-bottom: 7px; }}
    .field {{ width: 100%; }}
    .error {{ color: var(--danger); font-size: 13px; margin-top: 12px; min-height: 18px; }}
    .btn {{ width: 100%; margin-top: 8px; height: 42px; font-size: 15px; }}
  </style>
</head>
<body>
  <div class="card">
    <div class="logo">MIXER<span>CUP</span> Admin</div>
    <form id="form">
      <div class="form-group">
        <label for="username">Имя пользователя</label>
        <input class="field" id="username" type="text" placeholder="support / broadcast" autocomplete="username">
      </div>
      <div class="form-group">
        <label for="password">Пароль</label>
        <input class="field" id="password" type="password" autocomplete="current-password">
      </div>
      <button class="btn solid" type="submit" id="submit-btn">Войти</button>
      <div class="error" id="error"></div>
    </form>
  </div>
  <script>
    // redirect if already logged in
    (function() {{
      const role = sessionStorage.getItem('admin_role');
      if (role === 'support' || role === 'broadcast') {{
        window.location.href = role === 'support' ? '/admin/tickets' : '/admin/broadcast';
      }}
    }})();

    document.getElementById('form').addEventListener('submit', async (e) => {{
      e.preventDefault();
      const btn = document.getElementById('submit-btn');
      const err = document.getElementById('error');
      btn.disabled = true; btn.textContent = 'Вхожу...'; err.textContent = '';
      try {{
        const res = await fetch('/admin/token', {{
          method: 'POST',
          headers: {{'Content-Type': 'application/json'}},
          body: JSON.stringify({{
            username: document.getElementById('username').value,
            password: document.getElementById('password').value
          }})
        }});
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || 'Ошибка входа');
        sessionStorage.setItem('admin_role', data.role);
        window.location.href = data.role === 'support' ? '/admin/tickets' : '/admin/broadcast';
      }} catch (e) {{
        err.textContent = e.message || String(e);
        btn.disabled = false; btn.textContent = 'Войти';
      }}
    }});
  </script>
</body>
</html>"""


def render_admin_tickets_ui() -> str:
    return f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Тикеты — Admin</title>
  <style>
    {_COMMON_CSS}
    .shell {{ width: min(1280px, calc(100vw - 28px)); margin: 0 auto; padding: 24px 0 40px; }}
    .topbar {{
      display: flex; justify-content: space-between; align-items: center;
      margin-bottom: 20px;
    }}
    .logo {{ font-size: 18px; font-weight: 800; letter-spacing: -.5px; }}
    .logo span {{ color: var(--accent); }}
    .nav {{ display: flex; gap: 8px; align-items: center; }}
    .nav a {{
      color: var(--muted); text-decoration: none; font-size: 13px;
      padding: 6px 10px; border-radius: var(--radius-sm);
      border: 1px solid transparent;
    }}
    .nav a.active {{
      color: var(--accent); border-color: var(--accent);
      background: var(--accent-dim);
    }}
    .nav a:hover:not(.active) {{ color: var(--text); border-color: var(--line); }}
    .header {{
      background: var(--panel); border: 1px solid var(--line);
      border-radius: var(--radius) var(--radius) 0 0;
      padding: 18px; display: flex; gap: 14px;
      align-items: flex-end; justify-content: space-between; flex-wrap: wrap;
    }}
    .header h1 {{ margin: 0; font-size: 28px; font-weight: 800; }}
    .updated {{ color: var(--muted); font-size: 13px; margin-top: 6px; }}
    .controls {{ display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }}
    .search {{ width: clamp(260px, 30vw, 480px); }}
    .metrics {{
      display: grid; grid-template-columns: repeat(5, minmax(0,1fr));
      border: 1px solid var(--line); border-top: 0;
      background: #111519;
    }}
    .metric {{ padding: 14px 16px; border-right: 1px solid var(--line); }}
    .metric:last-child {{ border-right: 0; }}
    .metric strong {{ display: block; font-size: 22px; color: var(--accent); line-height: 1; }}
    .metric span {{ display: block; margin-top: 5px; color: var(--muted); font-size: 12px; }}
    .metric.overdue strong {{ color: var(--warn); }}
    .table-wrap {{
      border: 1px solid var(--line); border-top: 0;
      border-radius: 0 0 var(--radius) var(--radius);
      background: var(--panel); overflow: hidden;
    }}
    table {{ width: 100%; border-collapse: collapse; table-layout: fixed; }}
    th, td {{ padding: 11px 14px; border-bottom: 1px solid var(--line); vertical-align: top; text-align: left; }}
    th {{ color: var(--muted); font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: .5px; }}
    tr:last-child td {{ border-bottom: 0; }}
    tr.clickable:hover td {{ background: #0f1419; cursor: pointer; }}
    .col-code {{ width: 120px; }}
    .col-source {{ width: 100px; }}
    .col-age {{ width: 130px; }}
    .col-status {{ width: 160px; }}
    .col-overdue {{ width: 110px; }}
    .col-actions {{ width: 130px; }}
    .msg-text {{ max-height: 60px; overflow: hidden; line-height: 1.35; overflow-wrap: anywhere; }}
    .user-name {{ margin-top: 5px; font-weight: 700; font-size: 13px; overflow-wrap: anywhere; }}
    .empty, .err {{ padding: 40px; text-align: center; color: var(--muted); }}
    .err {{ color: var(--danger); }}
    /* Modal */
    .backdrop {{
      display: none; position: fixed; inset: 0;
      background: rgba(0,0,0,.78); z-index: 100;
      align-items: center; justify-content: center; padding: 16px;
    }}
    .backdrop.open {{ display: flex; }}
    .modal {{
      background: var(--panel); border: 1px solid var(--line);
      border-radius: var(--radius); width: min(700px, 100%);
      max-height: 86vh; display: flex; flex-direction: column;
    }}
    .modal-head {{
      display: flex; align-items: center; justify-content: space-between;
      padding: 14px 18px; border-bottom: 1px solid var(--line); flex-shrink: 0; gap: 12px;
    }}
    .modal-head h2 {{ margin: 0; font-size: 15px; font-weight: 700; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    .modal-head-meta {{ display: flex; gap: 6px; align-items: center; flex-shrink: 0; }}
    .modal-body {{ padding: 16px 18px 20px; overflow-y: auto; flex: 1; }}
    .modal-close {{
      background: transparent; border: 1px solid var(--line); color: var(--muted);
      border-radius: var(--radius-sm); cursor: pointer; font-size: 18px;
      width: 32px; height: 32px; display: flex; align-items: center; justify-content: center; flex-shrink: 0;
    }}
    .modal-close:hover {{ color: var(--text); border-color: var(--text); }}
    /* Chat bubbles */
    .chat-log {{ display: flex; flex-direction: column; gap: 8px; }}
    .chat-msg {{ display: flex; flex-direction: column; max-width: 76%; }}
    .chat-msg.from-user {{ align-self: flex-start; align-items: flex-start; }}
    .chat-msg.from-support {{ align-self: flex-end; align-items: flex-end; }}
    .chat-sender {{ font-size: 12px; color: var(--muted); margin-bottom: 4px; font-weight: 600; padding: 0 4px; }}
    .chat-bubble {{
      padding: 9px 13px; line-height: 1.5; font-size: 14px;
      word-break: break-word; white-space: pre-wrap;
    }}
    .from-user .chat-bubble {{
      background: var(--panel-2); border: 1px solid var(--line);
      border-radius: 4px 14px 14px 14px;
    }}
    .from-support .chat-bubble {{
      background: rgba(110,231,183,.09); border: 1px solid rgba(110,231,183,.22);
      border-radius: 14px 4px 14px 14px;
    }}
    .chat-time {{ font-size: 11px; color: var(--muted); margin-top: 3px; padding: 0 4px; }}
    .chat-tg-link {{
      display: inline-flex; align-items: center; gap: 7px;
      color: var(--accent); text-decoration: none; font-size: 13px;
      padding: 7px 12px; background: rgba(110,231,183,.07);
      border: 1px solid rgba(110,231,183,.2); border-radius: 8px; line-height: 1;
    }}
    .chat-tg-link:hover {{ background: rgba(110,231,183,.15); }}
    .chat-system {{
      align-self: center; font-size: 12px; color: var(--muted);
      background: rgba(255,255,255,.04); border: 1px solid var(--line);
      border-radius: 999px; padding: 4px 14px; text-align: center; margin: 4px 0;
    }}
    .chat-system a {{ color: inherit; text-decoration: none; }}
    .chat-system a:hover {{ color: var(--text); }}
    .filters {{ display: flex; gap: 6px; align-items: center; }}
    .filter-btn {{
      height: 32px; padding: 0 12px; font-size: 13px; font-weight: 600;
      border-radius: var(--radius-sm); cursor: pointer;
      border: 1px solid var(--line); background: transparent; color: var(--muted);
    }}
    .filter-btn.active {{ border-color: var(--accent); color: var(--accent); background: var(--accent-dim); }}
    .filter-btn.warn-filter.active {{ border-color: var(--warn); color: var(--warn); background: var(--warn-dim); }}
    @media (max-width: 860px) {{
      .metrics {{ grid-template-columns: repeat(2, 1fr); }}
      .metric:nth-child(2) {{ border-right: 0; }}
      .metric:nth-child(1),.metric:nth-child(2) {{ border-bottom: 1px solid var(--line); }}
      .header {{ display: block; }}
      .controls {{ margin-top: 14px; }}
      table, thead, tbody, tr, th, td {{ display: block; }}
      thead {{ display: none; }}
      tr {{ border-bottom: 1px solid var(--line); padding: 8px 0; }}
      tr:last-child {{ border-bottom: 0; }}
      td {{ border: 0; padding: 6px 12px; }}
      td::before {{ content: attr(data-label); display: block; color: var(--muted); font-size: 11px; text-transform: uppercase; margin-bottom: 3px; }}
      .col-code,.col-source,.col-age,.col-status,.col-overdue,.col-actions {{ width: auto; }}
    }}
  </style>
</head>
<body>
  <main class="shell">
    <div class="topbar">
      <div class="logo">MIXER<span>CUP</span></div>
      <nav class="nav">
        <a href="/admin/tickets" class="active">Тикеты</a>
        <a id="broadcast-link" href="/admin/broadcast" style="display:none">Рассылка</a>
        <button class="btn danger" style="height:32px;padding:0 10px;font-size:13px" onclick="logout()">Выйти</button>
      </nav>
    </div>

    <section class="header">
      <div>
        <h1>Открытые тикеты</h1>
        <div class="updated" id="updated">Загрузка...</div>
      </div>
      <div class="controls">
        <input class="field search" id="search" placeholder="Поиск по коду, пользователю, тексту">
        <div class="filters">
          <button class="filter-btn active" data-filter="all">Все</button>
          <button class="filter-btn" data-filter="new">Ждёт реакции</button>
          <button class="filter-btn" data-filter="answered">Ждёт закрытия</button>
          <button class="filter-btn warn-filter" data-filter="overdue">Просроченные</button>
        </div>
        <select class="field" id="source">
          <option value="">Все источники</option>
          <option value="direct">Директ</option>
          <option value="comment">Комментарии</option>
        </select>
        <button class="btn warn" id="close-overdue-btn" style="display:none" type="button">Закрыть просроченные</button>
        <button class="btn" id="refresh" type="button">Обновить</button>
      </div>
    </section>

    <section class="metrics" id="metrics"></section>
    <section class="table-wrap" id="table"><div class="empty">Загрузка тикетов...</div></section>
  </main>

  <!-- Message history modal -->
  <div class="backdrop" id="backdrop">
    <div class="modal">
      <div class="modal-head">
        <h2 id="modal-title">История тикета</h2>
        <div class="modal-head-meta" id="modal-meta"></div>
        <button class="modal-close" id="modal-close">×</button>
      </div>
      <div class="modal-body" id="modal-body"><div class="empty">Загрузка...</div></div>
    </div>
  </div>

  <script>
    {_AUTH_JS}

    // --- Auth guard ---
    (function() {{
      const role = getRole();
      if (!role) {{ window.location.href = '/admin/login'; return; }}
      if (role !== 'support') {{ window.location.href = '/admin/login'; }}
    }})();

    const $ = id => document.getElementById(id);
    let tickets = [];
    let filterMode = 'all';
    const closingIds = new Set();
    const closeQueue = [];
    let closeInFlight = false;

    const statusLabels = {{
      new: 'Ждёт реакции', reacted: 'В работе', answered: 'Ждёт закрытия'
    }};
    const sourceLabels = {{ direct: 'Директ', comment: 'Комментарии' }};

    function escHtml(v) {{
      return String(v ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
    }}
    function fmtDate(v) {{
      if (!v) return '';
      const d = new Date(v);
      if (isNaN(d)) return v;
      return d.toLocaleString('ru-RU', {{dateStyle:'short',timeStyle:'short'}});
    }}
    function age(v) {{
      if (!v) return '';
      const m = Math.max(0, Math.floor((Date.now() - new Date(v)) / 60000));
      if (m < 60) return m + ' мин';
      const h = Math.floor(m/60);
      if (h < 24) return h + ' ч ' + (m%60) + ' мин';
      return Math.floor(h/24) + ' д ' + (h%24) + ' ч';
    }}

    function filtered() {{
      const q = $('search').value.trim().toLowerCase();
      const src = $('source').value;
      return tickets.filter(t => {{
        if (filterMode === 'overdue' && !t.is_overdue) return false;
        if (filterMode === 'new' && t.status !== 'new' && t.status !== 'reacted') return false;
        if (filterMode === 'answered' && t.status !== 'answered') return false;
        if (src && t.source_type !== src) return false;
        if (!q) return true;
        return [t.ticket_code, t.display_name, t.username, t.user_id, t.user_message_text]
          .some(v => String(v??'').toLowerCase().includes(q));
      }});
    }}

    function renderMetrics(list) {{
      const total = list.length;
      const newC = list.filter(t => t.status === 'new').length;
      const reacted = list.filter(t => t.status === 'reacted').length;
      const answered = list.filter(t => t.status === 'answered').length;
      const overdue = list.filter(t => t.is_overdue).length;
      $('close-overdue-btn').style.display = overdue > 0 ? '' : 'none';
      $('metrics').innerHTML = `
        <div class="metric"><strong>${{total}}</strong><span>Открыто</span></div>
        <div class="metric"><strong>${{newC}}</strong><span>Ждёт реакции</span></div>
        <div class="metric"><strong>${{reacted}}</strong><span>В работе</span></div>
        <div class="metric"><strong>${{answered}}</strong><span>Ждёт закрытия</span></div>
        <div class="metric overdue"><strong>${{overdue}}</strong><span>Просрочено</span></div>
      `;
    }}

    function render() {{
      const list = filtered();
      renderMetrics(tickets);
      if (!list.length) {{
        $('table').innerHTML = '<div class="empty">Тикетов не найдено</div>';
        return;
      }}
      const rows = list.map(t => `
        <tr class="clickable" data-id="${{t.id}}">
          <td class="col-code" data-label="Тикет">
            <strong>${{escHtml(t.ticket_code || '#'+t.id)}}</strong>
            <div class="muted">ID ${{t.id}}</div>
          </td>
          <td class="col-source" data-label="Источник">
            <span class="badge">${{sourceLabels[t.source_type]||t.source_type}}</span>
          </td>
          <td data-label="Сообщение">
            <div class="msg-text">${{escHtml(t.user_message_text||'Без текста')}}</div>
            <div class="user-name">${{escHtml(t.display_name)}}</div>
          </td>
          <td class="col-age" data-label="Поступил">
            ${{fmtDate(t.received_at_utc)}}
            <div class="muted">${{age(t.received_at_utc)}} назад</div>
          </td>
          <td class="col-status" data-label="Статус">
            <span class="badge green">${{statusLabels[t.status]||t.status}}</span>
          </td>
          <td class="col-overdue" data-label="Просрочен">
            ${{t.is_overdue ? '<span class="badge warn">Просрочен</span>' : '<span class="muted">—</span>'}}
          </td>
          <td class="col-actions" data-label="Действия" onclick="event.stopPropagation()">
            <div style="display:flex;gap:6px;flex-wrap:wrap">
              ${{t.support_url ? `<a class="btn" href="${{t.support_url}}" target="_blank" rel="noreferrer" style="font-size:12px;height:32px;padding:0 10px">TG</a>` : ''}}
              <button class="btn danger${{closingIds.has(t.id)?' queued':''}}" data-close="${{t.id}}" style="font-size:12px;height:32px;padding:0 10px" ${{closingIds.has(t.id)?'disabled':''}}>
                ${{closingIds.has(t.id)?'..':'Закрыть'}}
              </button>
            </div>
          </td>
        </tr>
      `).join('');
      $('table').innerHTML = `
        <table>
          <thead>
            <tr>
              <th class="col-code">Тикет</th>
              <th class="col-source">Источник</th>
              <th>Сообщение</th>
              <th class="col-age">Поступил</th>
              <th class="col-status">Статус</th>
              <th class="col-overdue">Просрочен</th>
              <th class="col-actions">Действия</th>
            </tr>
          </thead>
          <tbody>${{rows}}</tbody>
        </table>
      `;
    }}

    async function loadTickets() {{
      if (closeInFlight || closeQueue.length) return;
      $('refresh').disabled = true;
      try {{
        const res = await fetch('/admin/api/tickets', {{ headers: authHeaders() }});
        if (handleAuthError(res)) return;
        const data = await res.json();
        if (!data.ok) throw new Error(data.detail || 'Ошибка загрузки');
        tickets = data.tickets;
        $('updated').textContent = 'Обновлено: ' + new Date().toLocaleTimeString('ru-RU');
        render();
      }} catch(e) {{
        $('table').innerHTML = `<div class="err">${{escHtml(e.message||e)}}</div>`;
      }} finally {{
        $('refresh').disabled = false;
      }}
    }}

    function closeTicket(id) {{
      if (!confirm('Закрыть тикет #' + id + '?')) return;
      if (closingIds.has(id)) return;
      closingIds.add(id); closeQueue.push(id);
      render(); processCloseQueue();
    }}

    async function processCloseQueue() {{
      if (closeInFlight) return;
      closeInFlight = true; $('refresh').disabled = true;
      try {{
        while (closeQueue.length) {{
          const id = closeQueue.shift();
          try {{
            const res = await fetch('/admin/api/tickets/'+id+'/close', {{
              method: 'POST', headers: authHeaders()
            }});
            if (handleAuthError(res)) return;
            const data = await res.json();
            if (!data.ok) throw new Error(data.detail || 'Ошибка');
            tickets = tickets.filter(t => t.id !== id);
          }} catch(e) {{
            alert('Тикет #' + id + ': ' + (e.message||e));
          }} finally {{
            closingIds.delete(id); render();
          }}
        }}
      }} finally {{
        closeInFlight = false; $('refresh').disabled = false;
      }}
    }}

    async function closeAllOverdue() {{
      const overdueCount = tickets.filter(t => t.is_overdue).length;
      if (!confirm('Закрыть ' + overdueCount + ' просроченных тикетов?')) return;
      $('close-overdue-btn').disabled = true; $('close-overdue-btn').textContent = 'Закрываю...';
      try {{
        const res = await fetch('/admin/api/tickets/close-overdue', {{
          method: 'POST', headers: authHeaders()
        }});
        if (handleAuthError(res)) return;
        const data = await res.json();
        if (!data.ok) throw new Error(data.detail || 'Ошибка');
        await loadTickets();
      }} catch(e) {{
        alert('Ошибка: ' + (e.message||e));
      }} finally {{
        $('close-overdue-btn').disabled = false; $('close-overdue-btn').textContent = 'Закрыть просроченные';
      }}
    }}

    // Message history modal
    async function openHistory(id) {{
      $('backdrop').classList.add('open');
      $('modal-body').innerHTML = '<div class="empty">Загрузка...</div>';
      $('modal-title').textContent = 'История тикета #' + id;
      try {{
        const res = await fetch('/admin/api/tickets/'+id+'/messages', {{ headers: authHeaders() }});
        if (handleAuthError(res)) return;
        const data = await res.json();
        if (!data.ok) throw new Error(data.detail || 'Ошибка');
        renderHistory(data);
      }} catch(e) {{
        $('modal-body').innerHTML = `<div class="err">${{escHtml(e.message||e)}}</div>`;
      }}
    }}

    function renderHistory(data) {{
      const t = data.ticket;
      $('modal-title').textContent = t.ticket_code || ('#' + t.id);
      $('modal-meta').innerHTML = `
        <span class="badge">${{sourceLabels[t.source_type]||t.source_type}}</span>
        ${{(function(){{
          const now = Date.now();
          const created = new Date(t.created_at_utc||t.received_at_utc);
          const isOverdue = !isNaN(created) && (now - created.getTime()) > 86400000;
          return isOverdue ? '<span class="badge warn">Просрочен</span>' : '';
        }})()}}
      `;

      const userName = escHtml(t.display_name);
      const items = data.events.map(ev => {{
        switch (ev.type) {{
          case 'created':
            return `
              <div class="chat-msg from-user">
                <div class="chat-sender">${{userName}}</div>
                <div class="chat-bubble">${{escHtml(ev.text || '')}}</div>
                <div class="chat-time">${{fmtDate(ev.time)}}</div>
              </div>`;

          case 'user_reply':
          case 'continuation':
            const uBody = ev.url
              ? `<a class="chat-tg-link" href="${{ev.url}}" target="_blank" rel="noreferrer">Открыть сообщение в Telegram</a>`
              : '<span style="opacity:.5">сообщение без текста</span>';
            return `
              <div class="chat-msg from-user">
                <div class="chat-sender">${{userName}}</div>
                <div class="chat-bubble">${{uBody}}</div>
                <div class="chat-time">${{fmtDate(ev.time)}}</div>
              </div>`;

          case 'answer_delivered':
            const sBody = ev.url
              ? `<a class="chat-tg-link" href="${{ev.url}}" target="_blank" rel="noreferrer">Открыть ответ в Telegram</a>`
              : '<span style="opacity:.5">ответ без текста</span>';
            return `
              <div class="chat-msg from-support">
                <div class="chat-sender">Поддержка</div>
                <div class="chat-bubble">${{sBody}}</div>
                <div class="chat-time">${{fmtDate(ev.time)}}</div>
              </div>`;

          case 'support':
            return `<div class="chat-system">${{
              ev.url
                ? `<a href="${{ev.url}}" target="_blank" rel="noreferrer">Тикет опубликован в Support Group</a>`
                : 'Опубликован в Support Group'
            }}</div>`;

          case 'reacted':
            return `<div class="chat-system">Взят в работу · ${{fmtDate(ev.time)}}</div>`;

          case 'answered':
            return `<div class="chat-system">Ответ отправлен · ${{fmtDate(ev.time)}}</div>`;

          case 'closed':
            return `<div class="chat-system">Тикет закрыт · ${{fmtDate(ev.time)}}</div>`;

          default:
            return `<div class="chat-system">${{escHtml(ev.type)}} · ${{fmtDate(ev.time)}}</div>`;
        }}
      }}).join('');
      $('modal-body').innerHTML = `<div class="chat-log">${{items || '<div class="empty">Нет данных</div>'}}</div>`;
    }}

    // Event wiring
    $('refresh').addEventListener('click', loadTickets);
    $('search').addEventListener('input', render);
    $('source').addEventListener('change', render);
    $('close-overdue-btn').addEventListener('click', closeAllOverdue);
    $('modal-close').addEventListener('click', () => $('backdrop').classList.remove('open'));
    $('backdrop').addEventListener('click', e => {{ if (e.target === $('backdrop')) $('backdrop').classList.remove('open'); }});

    document.addEventListener('click', e => {{
      const closeBtn = e.target.closest('[data-close]');
      if (closeBtn) {{ closeTicket(Number(closeBtn.dataset.close)); return; }}
      const row = e.target.closest('tr.clickable');
      if (row) openHistory(Number(row.dataset.id));
    }});

    document.querySelectorAll('.filter-btn').forEach(btn => {{
      btn.addEventListener('click', () => {{
        document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        filterMode = btn.dataset.filter;
        render();
      }});
    }});

    loadTickets();
  </script>
</body>
</html>"""


def render_admin_broadcast_ui() -> str:
    return f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Рассылка — Admin</title>
  <style>
    {_COMMON_CSS}
    main {{ width: min(1200px, calc(100vw - 32px)); margin: 0 auto; padding: 24px 0 44px; }}
    .topbar {{ display: flex; align-items: center; justify-content: space-between; gap: 20px; margin-bottom: 24px; }}
    .logo {{ font-size: 18px; font-weight: 800; letter-spacing: -.5px; }}
    .logo span {{ color: var(--accent); }}
    .nav {{ display: flex; gap: 8px; align-items: center; }}
    .nav a {{ color: var(--muted); text-decoration: none; font-size: 13px; padding: 6px 10px; border-radius: var(--radius-sm); border: 1px solid transparent; }}
    .nav a.active {{ color: var(--accent); border-color: var(--accent); background: var(--accent-dim); }}
    .nav a:hover:not(.active) {{ color: var(--text); border-color: var(--line); }}
    .layout {{ display: grid; grid-template-columns: minmax(0,420px) minmax(0,1fr); gap: 18px; }}
    .card {{ background: var(--panel); border: 1px solid var(--line); border-radius: var(--radius); }}
    .form-inner {{ padding: 20px; }}
    h1 {{ margin: 0 0 6px; font-size: 32px; font-weight: 800; }}
    .tag {{ color: var(--accent); border: 1px solid rgba(110,231,183,.35); padding: 7px 10px; font-size: 12px; font-weight: 600; border-radius: var(--radius-sm); }}
    label {{ display: block; color: var(--muted); font-size: 13px; margin: 0 0 7px; }}
    input, textarea {{
      width: 100%; color: var(--text); background: #080b0d;
      border: 1px solid var(--line); border-radius: var(--radius-sm);
      padding: 10px 12px; font: inherit; outline: none;
    }}
    textarea {{ resize: vertical; min-height: 120px; }}
    input:focus, textarea:focus {{ border-color: var(--accent); }}
    .fld {{ margin-bottom: 14px; }}
    .row {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }}
    .actions {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-top: 18px; }}
    .output {{ min-height: 500px; overflow: hidden; }}
    .bar {{
      display: flex; justify-content: space-between; align-items: center;
      padding: 14px 16px; border-bottom: 1px solid var(--line);
      background: rgba(30,37,48,.8);
    }}
    .status {{ color: var(--muted); font-size: 13px; }}
    .body {{ padding: 14px; overflow: auto; max-height: 640px; }}
    .stats {{ display: grid; grid-template-columns: repeat(4, minmax(0,1fr)); gap: 10px; margin-bottom: 14px; }}
    .stat {{ min-height: 74px; padding: 12px; border: 1px solid var(--line); border-radius: var(--radius-sm); background: #080b0d; }}
    .stat strong {{ display: block; font-size: 24px; line-height: 1; margin-bottom: 8px; }}
    .stat span {{ color: var(--muted); font-size: 12px; }}
    .ratio {{ display: grid; grid-template-columns: 1fr auto; align-items: center; gap: 14px; margin-bottom: 14px; padding: 12px; border: 1px solid var(--line); border-radius: var(--radius-sm); background: #080b0d; }}
    .ratio-track {{ height: 16px; display: flex; overflow: hidden; border-radius: 999px; background: rgba(255,255,255,.07); }}
    .ratio-ok {{ background: var(--accent); min-width: 0; }}
    .ratio-fail {{ background: var(--danger); min-width: 0; }}
    .ratio-labels {{ display: flex; gap: 14px; color: var(--muted); font-size: 12px; white-space: nowrap; }}
    .ratio-labels strong {{ color: var(--text); font-size: 17px; margin-right: 4px; }}
    .switcher {{ display: flex; gap: 8px; margin-bottom: 12px; }}
    .switcher .btn {{ min-width: 130px; }}
    .switcher .btn.off {{ background: var(--panel-2); border-color: var(--line); color: var(--muted); }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ text-align: left; padding: 9px 8px; border-bottom: 1px solid rgba(255,255,255,.06); vertical-align: top; }}
    th {{ color: var(--muted); font-weight: 600; }}
    .pill {{ display: inline-block; padding: 3px 7px; border-radius: 999px; background: var(--accent-dim); color: var(--accent); font-size: 12px; }}
    .err-text {{ color: var(--danger); }}
    pre {{ margin: 0; white-space: pre-wrap; color: var(--muted); font-size: 13px; }}
    @media (max-width: 860px) {{
      .layout {{ display: block; }}
      .output {{ margin-top: 16px; }}
      .stats {{ grid-template-columns: repeat(2,1fr); }}
      .ratio {{ grid-template-columns: 1fr; }}
    }}
  </style>
</head>
<body>
  <main>
    <div class="topbar">
      <div class="logo">MIXER<span>CUP</span></div>
      <nav class="nav">
        <a id="tickets-link" href="/admin/tickets" style="display:none">Тикеты</a>
        <a href="/admin/broadcast" class="active">Рассылка</a>
        <button class="btn danger" style="height:32px;padding:0 10px;font-size:13px" onclick="logout()">Выйти</button>
      </nav>
    </div>
    <header style="display:flex;align-items:flex-end;justify-content:space-between;gap:20px;margin-bottom:24px">
      <h1>Direct Broadcast</h1>
      <div class="tag">production contour</div>
    </header>
    <div class="layout">
      <section class="card form-inner">
        <div class="fld">
          <label for="usernames">Usernames</label>
          <textarea id="usernames" spellcheck="false" placeholder="@username&#10;another_username"></textarea>
        </div>
        <div class="fld">
          <label for="message">Текст рассылки</label>
          <textarea id="message" placeholder="Текст рассылки"></textarea>
        </div>
        <div class="row">
          <div class="fld">
            <label for="delay">Интервал, сек</label>
            <input id="delay" type="number" min="0" max="60" step="0.5" value="2">
          </div>
          <div class="fld">
            <label for="chat">Direct chat id</label>
            <input id="chat" type="text" placeholder="-207...">
          </div>
        </div>
        <div class="actions">
          <button class="btn off switcher-like" id="preview" style="background:var(--panel-2);border-color:var(--line);color:var(--muted)">Preview</button>
          <button class="btn solid" id="send">Отправить</button>
        </div>
      </section>
      <section class="card output">
        <div class="bar">
          <strong>Recipients</strong>
          <span class="status" id="status">idle</span>
        </div>
        <div class="body" id="result"><pre>Запустите preview перед отправкой.</pre></div>
      </section>
    </div>
  </main>
  <script>
    {_AUTH_JS}

    (function() {{
      const role = getRole();
      if (!role) {{ window.location.href = '/admin/login'; return; }}
      if (role !== 'broadcast') {{ window.location.href = '/admin/login'; }}
    }})();

    const $ = id => document.getElementById(id);
    const endpoint = '/internal/broadcast/direct/by-usernames';
    let lastReport = null;
    let activeList = 'success';

    function usernames() {{
      return $('usernames').value.split(/[\\n,;]+/).map(v => v.trim()).filter(Boolean);
    }}
    function payload(dryRun) {{
      const chat = $('chat').value.trim();
      return {{
        text: $('message').value,
        usernames: usernames(),
        direct_chat_id: chat ? Number(chat) : null,
        dry_run: dryRun,
        delay_seconds: Number($('delay').value || 0)
      }};
    }}

    async function submit(dryRun) {{
      $('status').textContent = dryRun ? 'previewing...' : 'sending...';
      $('preview').disabled = true; $('send').disabled = true;
      try {{
        const res = await fetch('/admin/api/broadcast/by-usernames', {{
          method: 'POST',
          headers: {{ ...authHeaders(), 'Content-Type': 'application/json' }},
          body: JSON.stringify(payload(dryRun))
        }});
        if (handleAuthError(res)) return;
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || res.statusText);
        render(data);
        $('status').textContent = dryRun
          ? `found ${{data.lookup.found.length}}, missing ${{data.lookup.missing.length}}`
          : `sent ${{data.sent}}, failed ${{data.failed}}`;
      }} catch(e) {{
        $('result').innerHTML = `<pre class="err-text">${{String(e.message||e)}}</pre>`;
        $('status').textContent = 'error';
      }} finally {{
        $('preview').disabled = false; $('send').disabled = false;
      }}
    }}

    function render(data) {{
      lastReport = buildReport(data);
      activeList = lastReport.success.length ? 'success' : 'failed';
      renderReport();
    }}
    function buildReport(data) {{
      const byTopic = new Map();
      for (const item of data.lookup.found) byTopic.set(`${{item.chat_id}}:${{item.direct_messages_topic_id}}`, item);
      const success = [], failed = [], sentTopics = new Set();
      for (const r of (data.results||[])) {{
        const key = `${{r.chat_id}}:${{r.direct_messages_topic_id}}`;
        sentTopics.add(key);
        const meta = byTopic.get(key)||{{}};
        const row = {{ username: r.username||meta.username||'', first_name: meta.first_name||'', last_name: meta.last_name||'', chat_id: r.chat_id, direct_messages_topic_id: r.direct_messages_topic_id, status: r.status, reason: r.error||r.status }};
        if (r.status==='sent'||r.status==='dry_run') success.push(row); else failed.push(row);
      }}
      if (!(data.results||[]).length) {{
        for (const item of data.lookup.found) {{
          success.push({{ username: item.username||'', first_name: item.first_name||'', last_name: item.last_name||'', chat_id: item.chat_id, direct_messages_topic_id: item.direct_messages_topic_id, status: data.dry_run?'dry_run':'resolved', reason: data.dry_run?'ready':'resolved' }});
        }}
      }} else {{
        for (const item of data.lookup.found) {{
          if (!sentTopics.has(`${{item.chat_id}}:${{item.direct_messages_topic_id}}`))
            failed.push({{ username: item.username||'', first_name: '', last_name: '', chat_id: item.chat_id, direct_messages_topic_id: item.direct_messages_topic_id, status: 'not_sent', reason: 'no send result' }});
        }}
      }}
      for (const u of data.lookup.missing) failed.push({{ username: u, first_name:'', last_name:'', chat_id:'', direct_messages_topic_id:'', status:'missing', reason:'not found' }});
      for (const item of data.lookup.ambiguous) failed.push({{ username: item.username, first_name:'', last_name:'', chat_id:'', direct_messages_topic_id:'', status:'ambiguous', reason:'multiple topics' }});
      return {{ requested: data.lookup.requested_usernames.length, resolved: data.lookup.found.length, success, failed, dry_run: data.dry_run }};
    }}
    function esc(v) {{ return String(v).replace(/[&<>"']/g, c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c])); }}
    function renderReport() {{
      if (!lastReport) return;
      const list = activeList==='success' ? lastReport.success : lastReport.failed;
      const total = Math.max(lastReport.requested,1);
      const sp = Math.round((lastReport.success.length/total)*100);
      const fp = Math.max(0,100-sp);
      const rows = list.map(item => `<tr><td><span class="pill">@${{esc(item.username||'')}}</span></td><td>${{esc([item.first_name,item.last_name].filter(Boolean).join(' '))}}</td><td>${{item.chat_id||''}}</td><td>${{item.direct_messages_topic_id||''}}</td><td>${{esc(item.status||'')}}</td><td>${{esc(item.reason||'')}}</td></tr>`).join('');
      $('result').innerHTML = `
        <div class="stats">
          <div class="stat"><strong>${{lastReport.requested}}</strong><span>в списке</span></div>
          <div class="stat"><strong>${{lastReport.resolved}}</strong><span>найдены topic id</span></div>
          <div class="stat"><strong>${{lastReport.success.length}}</strong><span>${{lastReport.dry_run?'готовы':'успешно'}}</span></div>
          <div class="stat"><strong>${{lastReport.failed.length}}</strong><span>неуспешно</span></div>
        </div>
        <div class="ratio">
          <div class="ratio-track"><div class="ratio-ok" style="width:${{sp}}%"></div><div class="ratio-fail" style="width:${{fp}}%"></div></div>
          <div class="ratio-labels">
            <span><strong>${{sp}}%</strong>${{lastReport.dry_run?'готовы':'успешно'}}</span>
            <span><strong>${{fp}}%</strong>неуспешно</span>
          </div>
        </div>
        <div class="switcher">
          <button type="button" id="showOk" class="btn${{activeList==='success'?'':' off'}}">Успешные (${{lastReport.success.length}})</button>
          <button type="button" id="showFail" class="btn${{activeList==='failed'?'':' off'}}">Неуспешные (${{lastReport.failed.length}})</button>
        </div>
        <table>
          <thead><tr><th>Username</th><th>Name</th><th>Chat</th><th>Topic</th><th>Status</th><th>Reason</th></tr></thead>
          <tbody>${{rows||'<tr><td colspan="6">Пусто</td></tr>'}}</tbody>
        </table>
      `;
      $('showOk').addEventListener('click', () => {{ activeList='success'; renderReport(); }});
      $('showFail').addEventListener('click', () => {{ activeList='failed'; renderReport(); }});
    }}

    $('preview').addEventListener('click', () => submit(true));
    $('send').addEventListener('click', () => {{
      if (confirm('Отправить реальные сообщения Telegram?')) submit(false);
    }});
  </script>
</body>
</html>"""
