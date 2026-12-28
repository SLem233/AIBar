// Служебные задания AgentPulse. Модель и время запуска могут меняться.
function isCardJob(s) {
  if (s.agent !== 'claude-code' || s.project !== 'AgentPulse') return false;
  const title = (s.title || '').trim();
  return [
    'Работай без вопросов, последовательно, без субагентов и фоновых команд. Не выполняй --mark',
    'Обнови описания скиллов для карточки _sl-skills.',
    'Обнови описания хуков для карточки _sl-hooks.',
    'Обнови описания инструментов для карточки _sl-tools.',
  ].some(prefix => title.startsWith(prefix));
}

// В AgentPulse задача Codex записана как parent:child, у Claude есть префикс agent-.
function isSub(row) {
  return row.agent === 'codex' ? row.session_id.includes(':') : row.session_id.includes(':agent-');
}

function codexParents(sessions) {
  const parents = new Map();
  for (const row of sessions) {
    if (row.agent !== 'codex' || !isSub(row)) continue;
    const [parent, child] = row.session_id.split(':');
    parents.set(child, parent);
  }
  return row => {
    if (row.agent !== 'codex') return row.session_id.split(':agent-')[0];
    let id = row.session_id.split(':')[0];
    const seen = new Set();
    while (parents.has(id) && !seen.has(id)) {
      seen.add(id);
      id = parents.get(id);
    }
    return id;
  };
}

function visibleActivity() {
  if (!state.excludeAutomation) return state;
  const family = row => row.agent + '||' + row.session_id.split(':agent-')[0];
  const excluded = new Set(state.sessions.filter(isCardJob).map(family));
  const keep = row => !excluded.has(family(row));
  return {
    sessions: state.sessions.filter(keep),
    daily: state.daily.filter(keep),
    dailyModels: state.dailyModels.filter(keep),
    dailyTools: state.dailyTools.filter(keep),
  };
}

function compute() {
  const { period } = state;
  const { sessions: all, daily, dailyModels, dailyTools } = visibleActivity();
  const parentId = codexParents(all);
  const fragment = s => s.agent === 'claude-bali' && s.session_id.includes(':agent-project-');
  let maxTs = '';
  // Окно дат остаётся прежним при переключении фильтра.
  for (const s of state.sessions) if (s.last_ts > maxTs) maxTs = s.last_ts;
  const todayKey = mskDay(maxTs || new Date().toISOString());
  const cutoffMs = period ? (new Date(todayKey + 'T00:00:00+03:00').getTime() - (period - 1) * 86400e3) : 0;
  const cutKey = period ? mskDay(new Date(cutoffMs).toISOString()) : '';
  const inWin = date => !period || date >= cutKey;

  const byKey = {};  // agent||session_id -> дневные срезы сессии
  for (const r of daily) {
    const k = r.agent + '||' + r.session_id;
    (byKey[k] || (byKey[k] = [])).push(r);
  }
  const modelKeys = new Set(dailyModels.map(r => r.agent + '||' + r.session_id));

  /* Профиль работы можно сузить до одного проекта. Проект берётся из строки
     сессии, а не из колонки дневного среза: так секция называет проекты ровно
     теми же именами, что и вся остальная страница (включая «Вне реестра»),
     и субагент автоматически наследует проект родителя. */
  const projOf = {};
  for (const s of all) projOf[s.agent + '||' + s.session_id] = s.project || 'Вне реестра';
  const projOfRow = r => projOf[r.agent + '||' + r.session_id] || 'Вне реестра';

  const callsByProj = {};  // для селектора: список не схлопывается после выбора
  for (const r of dailyTools) {
    if (!inWin(r.date)) continue;
    callsByProj[projOfRow(r)] = (callsByProj[projOfRow(r)] || 0) + (r.count || 0);
  }
  const actProjects = Object.entries(callsByProj)
    .sort((a, b) => b[1] - a[1]).map(([name, calls]) => ({ name, calls }));
  // Проект без вызовов в выбранном окне (сменили период) обнулил бы секцию —
  // молча возвращаемся ко «всем проектам»; render синхронизирует селектор.
  const actProject = callsByProj[state.actProject] ? state.actProject : '';
  const keep = r => !actProject || projOfRow(r) === actProject;

  const sess = [];  // сессии с активностью внутри окна
  let tAct = 0, tIn = 0, tOut = 0, tCache = 0, nSess = 0, nSub = 0;
  const byProj = {}, byAgent = {}, byType = {}, byModel = {}, byDayMap = {}, mtx = {}, outMap = {};
  const byEffort = {}, byApproval = {};  // атрибуты сессии, не суммы: считаем сессии
  const subTok = {}; // токены субагентов, приплюсовываются к родительской сессии в таблице
  const winTok = {}; // вклад сессии в период — для таблицы «Последние сессии»
  for (const s of all) {
    const key = s.agent + '||' + s.session_id;
    const rows = byKey[key];
    let inTok = 0, out = 0, cache = 0, act = 0;
    if (rows) {
      const win = rows.filter(r => inWin(r.date));
      if (!win.length) continue;  // внутри окна эта сессия не работала
      for (const r of win) {
        inTok += (r.input_tokens || 0) + (r.cache_creation_tokens || 0);
        out += r.output_tokens || 0;
        cache += r.cache_read_tokens || 0;
        if (r.time_reliable) act += r.active_seconds || 0;
      }
    } else {
      if (period && new Date(s.last_ts).getTime() < cutoffMs) continue;
      inTok = (s.input_tokens || 0) + (s.cache_creation_tokens || 0);
      out = s.output_tokens || 0;
      cache = s.cache_read_tokens || 0;
      act = s.time_reliable ? (s.active_seconds || 0) : 0;
    }
    sess.push(s);
    winTok[key] = { act, in: inTok, out };

    const sub = isSub(s);
    const proj = s.project || 'Вне реестра';
    // effort и режим одобрения — свойства сессии целиком, у субагента они
    // унаследованы от родителя и удвоили бы картину
    if (!sub && (!actProject || proj === actProject)) {
      if (s.effort) byEffort[s.effort] = (byEffort[s.effort] || 0) + 1;
      if (s.approval_mode) byApproval[s.approval_mode] = (byApproval[s.approval_mode] || 0) + 1;
    }
    tIn += inTok; tOut += out; tCache += cache;
    if (!sub || fragment(s)) tAct += act;
    if (!sub) nSess++; else {
      nSub++;
      const pid = parentId(s);
      const t = subTok[pid] || (subTok[pid] = { in: 0, out: 0 });
      t.in += inTok; t.out += out;
    }
    const bump = (map, k) => {
      const m = map[k] || (map[k] = { act: 0, in: 0, out: 0, sess: 0 });
      m.in += inTok; m.out += out;
      if (!sub || fragment(s)) m.act += act;
      if (!sub) m.sess++;
    };
    bump(byProj, proj); bump(byAgent, s.agent); bump(byType, s.task_type || 'без типа');
    const mm = mtx[proj + '||' + s.agent] || (mtx[proj + '||' + s.agent] = { act: 0, out: 0 });
    mm.out += out; if (!sub || fragment(s)) mm.act += act;
    // «Вне реестра»: сессии до отметки outliers_since помечены как «не для
    // анализа» и список не засоряют; всё новое появляется как обычно.
    if (!s.project && !sub && (!RAW.outliers_since || s.last_ts > RAW.outliers_since)) {
      const dir = s.cwd || '(папка неизвестна)';
      const om = outMap[dir] || (outMap[dir] = { act: 0, out: 0, sess: 0 });
      om.act += act; om.out += out; om.sess++;
    }
    // модели: у покрытых сессий берём из дневных срезов (ниже), иначе из итога
    if (!modelKeys.has(key)) {
      try { for (const [m, v] of Object.entries(JSON.parse(s.models_json || '{}'))) { if (m !== '<synthetic>') byModel[m] = (byModel[m] || 0) + v; } } catch (e) {}
    }
    if (!sub && s.first_ts) {
      const fk = mskDay(s.first_ts);
      (byDayMap[fk] || (byDayMap[fk] = { act: 0, out: 0, sess: 0 })).sess++;
      if (!rows && s.time_reliable) {  // без срезов — размазываем по дням сессии
        const lastKey = mskDay(s.last_ts), keys = [];
        for (let t = new Date(s.first_ts).getTime(); ; t += 86400e3) { const k = mskDay(new Date(t).toISOString()); keys.push(k); if (k >= lastKey) break; if (keys.length > 120) break; }
        const share = act / keys.length, oShare = out / keys.length;
        for (const k of keys) { const dm = byDayMap[k] || (byDayMap[k] = { act: 0, out: 0, sess: 0 }); dm.act += share; dm.out += oShare; }
      }
    }
  }
  for (const r of daily) {  // точные дни для графика
    if (!inWin(r.date)) continue;
    const dm = byDayMap[r.date] || (byDayMap[r.date] = { act: 0, out: 0, sess: 0 });
    // время субагентов не считается (как и везде), токены — считаются,
    // иначе сумма столбиков не сходится с KPI
    if (r.time_reliable && (!isSub(r) || fragment(r))) dm.act += r.active_seconds || 0;
    dm.out += r.output_tokens || 0;
  }
  for (const r of dailyModels) {  // точные модели по дням
    if (!inWin(r.date) || r.model === '<synthetic>') continue;
    byModel[r.model] = (byModel[r.model] || 0) + (r.output_tokens || 0);
  }
  const byCat = {}, byTool = {};
  let tCalls = 0;
  for (const r of dailyTools) {
    if (!inWin(r.date) || !keep(r)) continue;
    const n = r.count || 0;
    byCat[r.category] = (byCat[r.category] || 0) + n;
    byTool[r.tool] = (byTool[r.tool] || 0) + n;
    tCalls += n;
  }
  let tCompact = 0;  // метрика трения: сколько раз упёрлись в окно контекста
  for (const r of daily) if (inWin(r.date) && keep(r)) tCompact += r.compactions || 0;
  return { sess, todayKey, cutKey, tAct, tIn, tOut, tCache, nSess, nSub, byProj, byAgent, byType, byModel, byDayMap, mtx, outMap, subTok, winTok, maxTs, byCat, byTool, tCalls, tCompact, byEffort, byApproval, actProject, actProjects };
}
