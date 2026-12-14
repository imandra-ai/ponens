// ============================================================
// Theme
// ============================================================
function toggleTheme() {
  const current = document.documentElement.getAttribute('data-theme');
  const next = current === 'light' ? 'dark' : 'light';
  document.documentElement.setAttribute('data-theme', next);
  localStorage.setItem('ponens-theme', next);
  updateThemeButton(next);
  // Re-render views that use inline theme colors
  const activeView = document.querySelector('.top-view.active');
  if (activeView?.id === 'view-dag') renderDAGView();
  if (activeView?.id === 'view-funnel') renderFunnelView();
  if (activeView?.id === 'view-policy') renderPolicyView();
}

function updateThemeButton(theme) {
  const icon = document.getElementById('themeIcon');
  const label = document.getElementById('themeLabel');
  if (theme === 'light') {
    icon.innerHTML = '&#9728;';  // sun
    label.textContent = 'Dark';
  } else {
    icon.innerHTML = '&#9790;';  // moon
    label.textContent = 'Light';
  }
}

// Initialize theme from localStorage or system preference
{
  const saved = localStorage.getItem('ponens-theme');
  if (saved) {
    document.documentElement.setAttribute('data-theme', saved);
    updateThemeButton(saved);
  } else if (window.matchMedia('(prefers-color-scheme: light)').matches) {
    document.documentElement.setAttribute('data-theme', 'light');
    updateThemeButton('light');
  }
}

// ============================================================
// State
// ============================================================
let traceData = null;

// ============================================================
// Resize handle
// ============================================================
{
  const handle = document.getElementById('resizeHandle');
  const panel = document.getElementById('detailPanel');
  let dragging = false;

  handle.addEventListener('mousedown', (e) => {
    e.preventDefault();
    dragging = true;
    handle.classList.add('dragging');
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
  });

  document.addEventListener('mousemove', (e) => {
    if (!dragging) return;
    const mainArea = document.querySelector('.main-area');
    const rect = mainArea.getBoundingClientRect();
    const newWidth = rect.right - e.clientX;
    const clamped = Math.max(280, Math.min(newWidth, rect.width * 0.7));
    panel.style.width = clamped + 'px';
  });

  document.addEventListener('mouseup', () => {
    if (!dragging) return;
    dragging = false;
    handle.classList.remove('dragging');
    document.body.style.cursor = '';
    document.body.style.userSelect = '';
    // Re-render detail panel so Voronoi redraws at new width
    if (typeof _selectedActionId !== 'undefined' && _selectedActionId !== null) {
      selectAction(_selectedActionId);
    }
  });
}

// ============================================================
// Load
// ============================================================
const dropZone = document.getElementById('dropZone');
document.addEventListener('dragover', e => { e.preventDefault(); dropZone.classList.add('visible'); });
document.addEventListener('dragleave', e => { if (!e.relatedTarget) dropZone.classList.remove('visible'); });
document.addEventListener('drop', e => {
  e.preventDefault(); dropZone.classList.remove('visible');
  const f = e.dataTransfer.files[0];
  if (f) f.text().then(t => {
    loadTrace(JSON.parse(t));
    _currentDemoFile = '';
    updateDemoBadge('');
    showFileLabel(f.name);
    const select = document.getElementById('demoSelect');
    if (select) select.value = '';
  });
});
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeModal(); });

// ============================================================
// Demo trace management
// ============================================================
// Kept in sync with examples/manifest.json (the source of truth). prepare.mjs
// copies these files into demo-traces/ at build time.
const DEMO_TRACES = [
  { name: 'Stripe: 3DS + high-risk approval (proved)', file: 'demo-traces/stripe_v1_1.json' },
  { name: 'Payment Idempotency (proved)', file: 'demo-traces/sample_payment_idempotency.json' },
  { name: 'Auth State Machine (reachability)', file: 'demo-traces/sample_auth_xstate.json' },
  { name: 'ETL Refactor (conformance)', file: 'demo-traces/sample_etl_refactor.json' },
  { name: 'Form Validation', file: 'demo-traces/form_validation_v1_1.json' },
  { name: 'API Pagination', file: 'demo-traces/api_pagination_v1_1.json' },
  { name: 'Cart Reducer', file: 'demo-traces/cart_reducer_v1_1.json' },
];

let _currentDemoFile = '';

function initDemoSelector() {
  const select = document.getElementById('demoSelect');
  if (!select) return;
  // Clear existing options after the placeholder
  while (select.options.length > 1) select.remove(1);
  for (const demo of DEMO_TRACES) {
    const opt = document.createElement('option');
    opt.value = demo.file;
    opt.textContent = demo.name;
    select.appendChild(opt);
  }
  // Add separator + custom file option
  const sep = document.createElement('option');
  sep.disabled = true;
  sep.textContent = '────────────';
  select.appendChild(sep);
  const custom = document.createElement('option');
  custom.value = '__drop__';
  custom.textContent = 'Select a file to view';
  select.appendChild(custom);
}

function loadDemoTrace(file) {
  if (!file || file === '__drop__') {
    // In VS Code, delegate file picking to the extension
    if (window._vscodeManaged && typeof vscodeApi !== 'undefined') {
      vscodeApi.postMessage({ type: 'selectFile' });
      document.getElementById('demoSelect').value = _currentDemoFile || '';
      return;
    }
    // Browser: open native file picker dialog
    document.getElementById('demoSelect').value = _currentDemoFile || '';
    const input = document.createElement('input');
    input.type = 'file';
    input.accept = '.json';
    input.onchange = (e) => {
      const f = e.target.files[0];
      if (!f) return;
      const reader = new FileReader();
      reader.onload = (ev) => {
        let data;
        try {
          data = JSON.parse(ev.target.result);
        } catch (err) {
          alert('Invalid JSON file: ' + err.message);
          return;
        }
        loadTrace(data);
        _currentDemoFile = '';
        updateDemoBadge('');
        showFileLabel(f.name);
        document.getElementById('demoSelect').value = '';
      };
      reader.readAsText(f);
    };
    input.click();
    return;
  }
  // If inside VS Code webview, delegate to extension
  if (window._vscodeManaged && typeof vscodeApi !== 'undefined') {
    vscodeApi.postMessage({ type: 'loadDemo', file: file });
    return;
  }
  _currentDemoFile = file;
  fetch(file)
    .then(r => { if (!r.ok) throw new Error(r.statusText); return r.json(); })
    .then(data => {
      loadTrace(data);
      updateDemoBadge(file);
    })
    .catch(e => {
      console.error('Failed to load demo:', e);
      document.getElementById('demoSelect').value = _currentDemoFile;
    });
}

function updateDemoBadge(file) {
  const badge = document.getElementById('demoBadge');
  const select = document.getElementById('demoSelect');
  const fileLabel = document.getElementById('fileLabel');
  if (!badge) return;
  const isDemo = DEMO_TRACES.some(d => d.file === file);
  badge.style.display = isDemo ? '' : 'none';
  if (isDemo && fileLabel) fileLabel.style.display = 'none';
  if (select) select.value = file;
}

function showFileLabel(name) {
  const label = document.getElementById('fileLabel');
  const badge = document.getElementById('demoBadge');
  if (label) {
    label.textContent = name;
    label.title = name;
    label.style.display = '';
  }
  if (badge) badge.style.display = 'none';
}

// Initialize
initDemoSelector();

// Load default trace (skip if managed by VS Code extension). Default to the Stripe
// flagship — the richest story: a refuted-then-proved arc, a declared goal with a
// certified definition of done, meta-action steps, lineage, and declared residuals.
// A `?trace=<relative-url>` query param loads a specific trace instead of the flagship default —
// used by the internal gallery to deep-link each example. Restricted to relative paths (no absolute
// URLs / protocols) so the viewer only fetches from its own origin.
const _traceParam = (() => {
  try {
    const p = new URLSearchParams(window.location.search).get('trace');
    if (p && !/^([a-z]+:)?\/\//i.test(p) && !p.startsWith('/')) return p;
  } catch (e) { /* no URL API */ }
  return null;
})();

if (!window._vscodeManaged && !window.__ponensEmbedded && _traceParam) {
  _currentDemoFile = _traceParam;
  fetch(_traceParam).then(r => r.json()).then(data => {
    loadTrace(data);
    showFileLabel(_traceParam.split('/').pop());
    if (window._pendingFocus) _ponensApplyFocus(window._pendingFocus);  // walkthrough deep-link
  }).catch(e => console.error('Failed to load ?trace=', e));
} else if (!window._vscodeManaged && !window.__ponensEmbedded) {
  _currentDemoFile = 'demo-traces/stripe_v1_1.json';
  // Set dropdown immediately so it doesn't show placeholder
  const _sel = document.getElementById('demoSelect');
  if (_sel) _sel.value = _currentDemoFile;
  fetch(_currentDemoFile).then(r => r.json()).then(data => {
    loadTrace(data);
    updateDemoBadge(_currentDemoFile);
  }).catch(() => {
    _currentDemoFile = 'trace.json';
    if (_sel) _sel.value = 'trace.json';
    fetch('trace.json').then(r => r.json()).then(data => {
      loadTrace(data);
      updateDemoBadge('trace.json');
    }).catch(() => {});
  });
}

// ============================================================
// v1.0 / v1.1 normalization layer
// ============================================================
/**
 * The spec this viewer is built against. Only used to tell a reader that a trace predates it - the
 * viewer renders every version from 1.0 onward, so this is never a compatibility check.
 *
 * MODULE scope on purpose. An earlier edit anchored this on a comment line that turned out to be
 * INSIDE `normalizeTrace`, so both names became locals of that function; `renderTrace` then threw a
 * ReferenceError reaching for them, the header rendered (it runs first) and every view below it did
 * not. The demo page showed a title, a timestamp, and an empty body.
 */
const SPEC_VERSION = '1.14';

/** Compare two dotted versions numerically: `1.8` is BEFORE `1.13`, which a string compare gets wrong. */
function cmpSpec(a, b) {
  const pa = String(a).split('.').map(Number);
  const pb = String(b).split('.').map(Number);
  for (let i = 0; i < Math.max(pa.length, pb.length); i += 1) {
    const d = (pa[i] || 0) - (pb[i] || 0);
    if (d) return d < 0 ? -1 : 1;
  }
  return 0;
}

// An action's place in time (Trace Spec §8.1): its `seq` when the trace carries one, else its `id` - the order
// `ponens` reads every "before", "after" and "latest" in (lineage.step_time). Returns a function from an action id
// to its time, or null when the actions have no one order (`seq` on some only, repeated, or not an integer):
// ponens refuses such a trace, and the viewer keeps the list order it was given.
function _timeOf(trace) {
  const acts = (trace.actions || []).filter((a) => a && typeof a === 'object');
  const timed = acts.filter((a) => a.seq != null);
  if (!timed.length) return (aid) => aid;
  if (timed.length !== acts.length || timed.some((a) => !Number.isInteger(a.seq))
      || new Set(timed.map((a) => a.seq)).size !== timed.length) return null;
  const t = new Map(acts.map((a) => [a.id, a.seq]));
  return (aid) => (t.has(aid) ? t.get(aid) : aid);
}

function normalizeTrace(data) {
  // Detect version
  const version = data.spec_version || (data.artifacts ? '1.1' : '1.0');
  data._spec_version = version;

  if (version === '1.0') return; // no normalization needed

  // Show the actions in time order (§8.1 `seq`); a trace without `seq` is already in it. Ids are untouched.
  const when = _timeOf(data);
  data._time_order_error = !when;
  if (when && (data.actions || []).some((a) => a && a.seq != null)) {
    data.actions.sort((x, y) => when(x.id) - when(y.id));
  }

  // Residuals are first-class artifacts (§13, v1.8): fold any legacy top-level `residuals` list into
  // Residual artifacts so the DAG/list render them natively, then expose the residual *surface* back
  // on data.residuals (projected from the artifacts) so the surface/attention/goal views read one shape.
  _migrateResidualsInPlace(data);

  // Build artifact lookup
  const artifactMap = {};
  for (const art of (data.artifacts || [])) {
    artifactMap[art.artifact_id] = art;
  }
  data._artifactMap = artifactMap;
  data.residuals = _residualSurface(data);

  // Hydrate reasoning payloads onto actions from artifact payloads
  for (const action of (data.actions || [])) {
    // Store original artifact IDs for lineage tracing
    action._original_inputs = action.inputs ? [...action.inputs] : [];
    action._original_outputs = action.outputs ? [...action.outputs] : [];

    for (const outId of (action.outputs || [])) {
      const art = artifactMap[outId];
      if (!art || !art.payload) continue;

      switch (art.artifact_type) {
        case 'Formalization':
          action.formalization = art.payload;
          break;
        case 'IMLModel':
          // IMLModel may carry formalization payload
          if (art.payload.iml_code) action.formalization = art.payload;
          break;
        case 'VerificationGoal':
          action.vg_defined = art.payload;
          break;
        case 'VerificationResult':
          action.vg_result = art.payload;
          break;
        case 'Decomposition':
        case 'StateSpaceAnalysisResult':
          action.decomposition = art.payload;
          // Normalize target_symbol \u2192 target_function for rendering
          if (art.payload.target_symbol && !art.payload.target_function) {
            art.payload.target_function = art.payload.target_symbol;
          }
          break;
        case 'GeneratedTests':
          action.generated_tests = art.payload;
          break;
      }
    }

    // Resolve artifact IDs to display names
    action.inputs = (action.inputs || []).map(id => {
      const art = artifactMap[id];
      return art ? (art.name || art.artifact_id) : id;
    });
    action.outputs = (action.outputs || []).map(id => {
      const art = artifactMap[id];
      return art ? (art.name || art.artifact_id) : id;
    });
  }

  // Convert policies + policy_evaluations \u2192 process_properties
  if (data.policies && !data.process_properties) {
    const policyMap = {};
    for (const p of data.policies) policyMap[p.policy_id] = p;
    const evals = data.policy_evaluations || [];
    data.process_properties = evals.map(pe => ({
      name: (policyMap[pe.policy_id] || {}).name || pe.policy_id,
      passed: pe.status === 'passed' || pe.status === 'not_applicable',
      _policy: policyMap[pe.policy_id],
      _evaluation: pe
    }));
  }

  // Normalize flat metrics
  if (data.metrics) {
    for (const k of ['total_actions','decision_points','parallel_blocks','loops','max_loop_iterations']) {
      if (data.metrics[k] != null && data[k] == null) data[k] = data.metrics[k];
    }
  }
}

function validateTrace(data) {
  if (!data || typeof data !== 'object') return 'File does not contain a valid JSON object.';
  if (!Array.isArray(data.actions) || data.actions.length === 0) return 'Missing or empty "actions" array — this does not appear to be a Ponens trace file.';
  const first = data.actions[0];
  if (!first.type && !first.label) return 'Actions are missing required fields (type, label) — unrecognized trace format.';
  return null;
}

function loadTrace(data) {
  const err = validateTrace(data);
  if (err) {
    alert(err);
    return;
  }
  // A same-session refresh (the agent working) only GROWS the artifact set. Reset the per-trace DAG layout
  // + view ONLY for a genuinely fresh trace — the first load, or one whose graph shrank (a different/reset
  // trace) — so a brand-new trace still auto-fits, but live updates keep the user's zoom/pan and manual drags.
  const _prevArtCount = (traceData && Array.isArray(traceData.artifacts)) ? traceData.artifacts.length : -1;
  normalizeTrace(data);
  traceData = data;
  const _artCount = Array.isArray(traceData.artifacts) ? traceData.artifacts.length : 0;
  if (_prevArtCount < 0 || _artCount < _prevArtCount) {
    _dagNodeOverrides = {};      // reset per-trace DAG layout (manual drags + grouping)
    _dagGroupResiduals = false;
    _dagResidualGroupExpanded = false;
    _dagUserView = null;         // fresh trace → next DAG render fits to screen
  }

  // Header with optional version badge
  document.getElementById('traceMeta').innerHTML =
    `<span>LLM used: ${esc(data.model)}</span>`
    + `<span title="${esc(data.timestamp || '')}">Trace updated: ${esc(_fmtStamp(data.timestamp))}</span>`;
  // Show spec version next to title
  // The badge is the version of the TRACE's format, not of the viewer - but it sits beside the title,
  // so a bare `v1.8` reads as "this viewer is old" when it means "this trace was written against an
  // older spec". Say which, and mark a trace the current viewer has since moved past.
  const vBadgeEl = document.getElementById('headerVersionBadge');
  if (vBadgeEl) {
    if (data._spec_version && data._spec_version !== '1.0') {
      const v = String(data._spec_version);
      const behind = cmpSpec(v, SPEC_VERSION) < 0;
      vBadgeEl.textContent = 'trace spec v' + v;
      vBadgeEl.title = behind
        ? `This trace was written against spec ${v}; the current spec is ${SPEC_VERSION}. `
          + 'Older traces stay valid and render fully - newer fields are simply absent.'
        : `This trace declares spec ${v}.`;
      vBadgeEl.classList.toggle('is-behind', behind);
      vBadgeEl.style.display = '';
    } else {
      vBadgeEl.style.display = 'none';
    }
  }

  renderFlow(data);

  // Artifact-category counts are now rendered inside the Artifacts tab (renderDAGView), so there is
  // nothing to update in the top bar here.

  // Optional views/buttons: show when the NEW trace has the data, hide otherwise. (Previously these
  // were show-only, so switching demos left stale tabs from the prior trace — e.g. a Goals tab on a
  // trace with no goals.)
  const showEl = (id, cond) => { const el = document.getElementById(id); if (el) el.style.display = cond ? '' : 'none'; };
  const setCount = (id, n) => { const el = document.getElementById(id); if (el) el.textContent = n; };

  showEl('policiesBtn', !!data.policies?.length);
  showEl('policyViewBtn', !!data.policies?.length);
  setCount('policiesCount', data.policies?.length || 0);

  showEl('residualsBtn', !!data.residuals?.length);
  setCount('residualsCount', data.residuals?.length || 0);

  showEl('dagViewBtn', !!data.artifacts?.length);

  showEl('refModelsBtn', !!data.reference_models?.length);
  setCount('refModelsCount', data.reference_models?.length || 0);

  showEl('goalsViewBtn', !!data.goals?.length);

  // Goals is the high-level progress summary — land there when the trace has goals; else keep the
  // usual behavior (re-render the active view, falling back to Flow if its tab is now hidden).
  if (data.goals?.length) switchView('goals');
  else refreshActiveView();
}

// After a trace loads, re-render the currently-active view against the new data. If the active view's
// tab has been hidden (the new trace lacks that data), switch back to Flow so no stale pane shows.
function refreshActiveView() {
  const activeBtn = document.querySelector('.view-switcher button.active');
  let view = (((activeBtn && activeBtn.getAttribute('onclick')) || '').match(/switchView\('(\w+)'\)/) || [])[1] || 'flow';
  if (view !== 'flow') {
    const btn = document.querySelector(`.view-switcher button[onclick="switchView('${view}')"]`);
    if (!btn || btn.style.display === 'none') view = 'flow';
  }
  switchView(view); // toggles active tab/pane and re-renders (Flow is already rendered above)
}

function esc(s) {
  if (s == null) return '';
  const d = document.createElement('div'); d.textContent = String(s); return d.innerHTML;
}

// ============================================================
// Modal
// ============================================================
function openModal(kind, focusId) {
  const overlay = document.getElementById('modalOverlay');
  const title = document.getElementById('modalTitle');
  const body = document.getElementById('modalBody');

  const renderers = { vg: renderVGModal, formal: renderFormalModal, tests: renderTestsModal, policies: renderPoliciesModal, refmodels: renderRefModelsModal, residuals: renderResidualsModal };
  const titles = { vg: 'Verification Goals', formal: 'Formal Model', tests: 'Generated Tests', policies: 'Policies', refmodels: 'Reference Models', residuals: 'Gaps' };

  title.textContent = titles[kind] || kind;
  body.innerHTML = renderers[kind] ? renderers[kind]() : '';
  overlay.classList.add('open');

  if (focusId) {
    requestAnimationFrame(() => {
      const el = document.getElementById(focusId);
      if (el) {
        el.classList.add('expanded', 'highlight');
        el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        setTimeout(() => el.classList.remove('highlight'), 1500);
      }
    });
  }
}

function closeModal() {
  document.getElementById('modalOverlay').classList.remove('open');
}

// ============================================================
// Phase classification
// ============================================================
const PHASES = [
  { key:'research', label:'Research', icon:'\u{1F50D}', color:'#60a5fa',
    types: new Set(['SearchCode','SearchWeb','ReadFile','AnalyzeCode','ExploreDirectory','ReadDocumentation']) },
  { key:'planning', label:'Planning', icon:'\u{1F5FA}', color:'#a78bfa',
    types: new Set(['FormulatePlan','DecomposeTask','EstimateImpact']) },
  { key:'reasoning', label:'Formal Reasoning', icon:'\u{1F9E0}', color:'#a78bfa',
    match: a => a.category === 'reasoning' },
  { key:'decision', label:'Decision', icon:'\u{2666}', color:'#fb923c',
    match: a => a.category === 'gateway' },
  { key:'implementation', label:'Implementation', icon:'\u{270F}\uFE0F', color:'#34d399',
    types: new Set(['EditFile','CreateFile','DeleteFile','RenameFile','RunCommand']) },
  { key:'verification', label:'Testing', icon:'\u{2705}', color:'#22d3ee',
    types: new Set(['RunTests','TypeCheck','Lint','ManualVerification']) },
  { key:'vcs', label:'Version Control', icon:'\u{1F4BE}', color:'#f472b6',
    types: new Set(['GitCommit','GitStatus','GitDiff']) },
  { key:'communication', label:'Communication', icon:'\u{1F4AC}', color:'#fbbf24',
    types: new Set(['AskUser','ReportProgress','Explain']) },
];

function classifyAction(a) {
  for (const p of PHASES) {
    if (p.match && p.match(a)) return p;
    if (p.types && p.types.has(a.type)) return p;
  }
  return { key:'other', label:'Other', icon:'\u{25AA}', color:'#94a3b8' };
}

function activityIcon(type) {
  return {
    SearchCode:'\u{1F50D}', SearchWeb:'\u{1F310}', ReadFile:'\u{1F4C4}',
    AnalyzeCode:'\u{1F9E0}', EditFile:'\u{270F}\uFE0F', CreateFile:'\u{1F4DD}',
    DeleteFile:'\u{1F5D1}', RunTests:'\u{2705}', RunCommand:'\u{25B6}',
    GitCommit:'\u{1F4BE}', GitStatus:'\u{1F4CB}', GitDiff:'\u{1F504}',
    AskUser:'\u{1F4AC}', Explain:'\u{1F4A1}', FormulatePlan:'\u{1F5FA}',
    DecomposeTask:'\u{1F9E9}', TypeCheck:'\u{1F3AF}', Lint:'\u{1F9F9}',
    ExploreDirectory:'\u{1F4C2}', ReadDocumentation:'\u{1F4DA}',
    EstimateImpact:'\u{26A0}\uFE0F', RenameFile:'\u{1F3F7}',
    ManualVerification:'\u{1F50E}', ReportProgress:'\u{1F4CA}', SubProcess:'\u{1F500}',
    Formalize:'\u{1F4D0}', Decompose:'\u{1F9E9}', DefineVG:'\u{1F3AF}',
    Verify:'\u{2696}\uFE0F', GenerateTests:'\u{1F9EA}'
  }[type] || '\u{25AA}';
}

// ============================================================
// Flow rendering
// ============================================================
function zoomToolbar(trace) {
  // Count within the ACTIVE scope so the pills match what renderMetaLevel/renderActionLevel actually
  // render — an unscoped "Steps · 7" sitting over a 3-card scoped view reads as a bug.
  const _metasAll = trace.meta_actions || [], _actsAll = trace.actions || [];
  if (!_metasAll.length) return '';
  const _scope = _scopeActionIds(trace);
  const nMeta = _scope ? _metasAll.filter((m) => (m.action_ids || []).some((id) => _scope.has(id))).length : _metasAll.length;
  const nAct = _scope ? _actsAll.filter((a) => _scope.has(a.id)).length : _actsAll.length;
  const z = window._flowZoom;
  let tb = `<div class="zoom-toolbar"><span class="zoom-label">Zoom</span>
    <button class="zoom-btn ${z === 'meta' ? 'active' : ''}" onclick="setFlowZoom('meta')">Steps · ${nMeta}</button>
    <button class="zoom-btn ${z === 'actions' ? 'active' : ''}" onclick="setFlowZoom('actions')">Actions · ${nAct}</button>`;
  // Scope: restrict to a goal's relevance cone (from `ponens trace enrich`). Off-goal work belongs to
  // the General goal, so there is no separate "exploration" bucket.
  // EMBEDDED (desktop): the host pane owns scope (its picker pre-filters the trace to the current goal),
  // so this second, independent dropdown is redundant + confusing — show it only in the standalone viewer.
  const goals = (trace.goals || []).filter((g) => Array.isArray(g.cone) && g.cone.length);
  if (goals.length && !window.__ponensEmbedded) {
    const cur = window._flowScope || 'all';
    const clip = (s) => { s = String(s || ''); return s.length > 30 ? s.slice(0, 29) + '…' : s; };
    const opt = (v, l) => `<option value="${esc(v)}" ${cur === v ? 'selected' : ''}>${esc(l)}</option>`;
    // Each option's count is the number of actions that option will actually SHOW, so the dropdown number
    // and the resulting "Actions · N" pill always agree. "All steps" is the unscoped total; a goal is the
    // count of its cone's actions that are present (not the raw cone length, which may cite absent ids).
    const coneCount = (ids) => { const set = new Set(ids); return _actsAll.filter((a) => set.has(a.id)).length; };
    tb += `<span class="zoom-label" style="margin-left:14px;">Scope</span>`
      + `<select class="scope-sel" onchange="setFlowScope(this.value)">`
      + opt('all', `All steps · ${_actsAll.length}`)
      + goals.map((g) => opt(g.id, `Goal: ${clip(g.intent || g.id)} · ${coneCount(g.cone)}`)).join('')
      + `</select>`;
  }
  return tb + `</div>`;
}

function setFlowZoom(z) { window._flowZoom = z; window._focusMeta = null; renderFlow(traceData); }
function setFlowScope(s) { window._flowScope = s; window._focusMeta = null; renderFlow(traceData); }
function focusMeta(id) { window._focusMeta = id; renderFlow(traceData); }
// The action-id set for the current flow scope (a goal's cone / exploration), or null for "all".
function _scopeActionIds(trace) {
  const s = window._flowScope || 'all';
  if (s === 'all' || !s) return null;
  const g = (trace.goals || []).find((x) => x.id === s);
  return new Set((g && g.cone) || []);
}

function renderFocusBar(m, n) {
  const statusClass = { completed: 'ok', partial: 'warn', abandoned: 'err' }[m.status] || '';
  const srcLabel = { plan_declared: 'plan', turn_segmented: 'directive', intent_inferred: 'inferred' }[m.source] || m.source || '';
  let h = `<div class="focus-bar">
    <button class="focus-back" onclick="focusMeta(null)">‹ Steps</button>
    <span class="meta-id">${esc(m.id)}</span>
    <span class="focus-title">${esc(m.title)}</span>
    ${m.status ? `<span class="meta-status ${statusClass}">${esc(m.status)}</span>` : ''}
    ${srcLabel ? `<span class="meta-source ${esc(m.source)}">${esc(srcLabel)}</span>` : ''}
    <span class="meta-count">${n} action${n !== 1 ? 's' : ''}</span>
  </div>`;
  if (m.intent) h += `<div class="focus-intent">${esc(m.intent)}</div>`;
  if (m.outcome) h += `<div class="focus-outcome">\u2192 ${esc(m.outcome)}</div>`;
  return h;
}

function renderFlow(trace) {
  const panel = document.getElementById('flowPanel');
  let actions = trace.actions || [];
  const _scope = _scopeActionIds(trace);           // null = all; else restrict to a goal cone / exploration
  if (_scope) actions = actions.filter((a) => _scope.has(a.id));
  const vgs = trace.verification_goals || [];
  const hasMeta = (trace.meta_actions || []).length > 0;
  if (window._flowZoom === undefined) window._flowZoom = hasMeta ? 'meta' : 'actions';

  // Meta zoom with no focus \u2192 the list of steps.
  if (hasMeta && window._flowZoom === 'meta' && !window._focusMeta) {
    panel.innerHTML = zoomToolbar(trace) + renderMetaLevel(trace);
    return;
  }

  // Drilled into one step \u2192 show ONLY that step's actions.
  let focusM = null;
  if (hasMeta && window._flowZoom === 'meta' && window._focusMeta) {
    focusM = (trace.meta_actions || []).find(x => x.id === window._focusMeta);
    if (!focusM) { window._focusMeta = null; panel.innerHTML = zoomToolbar(trace) + renderMetaLevel(trace); return; }
    actions = actions.filter(a => a.meta_action_id === window._focusMeta);
  }

  const groups = [];
  let cur = null;
  for (const a of actions) {
    const phase = classifyAction(a);
    if (!cur || cur.key !== phase.key) { cur = { ...phase, actions: [a] }; groups.push(cur); }
    else cur.actions.push(a);
  }

  const vgByAction = {};
  for (const vg of vgs) for (const aid of (vg.related_actions || [])) (vgByAction[aid] = vgByAction[aid] || []).push(vg);

  let html = focusM ? renderFocusBar(focusM, actions.length)
    : `<div class="event-bookend">
    <div class="event-dot"></div>
    <div class="event-text">${esc(trace.trigger.description || trace.trigger.type)}</div>
  </div>`;

  let prevOutputs = [];
  for (let gi = 0; gi < groups.length; gi++) {
    const group = groups[gi];
    const firstInputs = group.actions[0].inputs || [];
    const shared = prevOutputs.filter(o => firstInputs.includes(o));
    if (shared.length) {
      html += `<div class="data-connector"><span class="arrow">\u2193</span>${shared.map(s => `<span class="data-tag" title="${esc(s)}">${esc(dagShortName(s))}</span>`).join('')}</div>`;
    } else if (gi > 0) {
      html += `<div class="data-connector"><span class="arrow">\u2193</span></div>`;
    }

    const labelText = esc(group.label);

    html += `<div class="phase-lane"><div class="phase-lane-header">
      <div class="phase-color" style="background:${group.color}"></div>
      <span class="phase-icon">${group.icon}</span>
      <span class="phase-label">${labelText}</span>
    </div><div class="lane-cards">`;

    // Group consecutive actions sharing a rationale into one step \u2014 the rationale
    // is the unit of intent, so "I did N things for this one reason" reads as one
    // card instead of N near-identical ones. Gateways/reasoning stay standalone.
    const steps = [];
    for (const a of group.actions) {
      const prev = steps[steps.length - 1];
      const special = a.category === 'gateway' || a.category === 'reasoning';
      if (prev && !special && !prev.special && (a.rationale || '').length > 0 &&
          (prev.rationale || '') === (a.rationale || '')) {
        prev.items.push(a);
      } else {
        steps.push({ rationale: a.rationale || '', special, items: [a] });
      }
    }

    for (let si = 0; si < steps.length; si++) {
      if (si > 0) html += `<div class="card-arrow">\u2192</div>`;
      const step = steps[si];
      html += step.items.length === 1
        ? actionCardHTML(step.items[0], vgByAction)
        : stepGroupHTML(step.items);
    }
    const lastAction = group.actions[group.actions.length - 1];
    if (lastAction) prevOutputs = lastAction.outputs || [];

    html += `</div></div>`;
  }

  if (!focusM) {
    html += `<div class="data-connector"><span class="arrow">\u2193</span></div>`;
    html += `<div class="event-bookend">
      <div class="event-dot end"></div>
      <div class="event-text">${esc(trace.outcome.summary || trace.outcome.type)}</div>
    </div>`;
  }

  panel.innerHTML = (focusM ? '' : zoomToolbar(trace)) + html;
}

// Meta-action level (§8.4): the declared structure — each step expandable to its actions.
function renderMetaLevel(trace) {
  let metas = trace.meta_actions || [];
  const scope = _scopeActionIds(trace);            // restrict steps to those touching the scoped actions
  if (scope) metas = metas.filter((m) => (m.action_ids || []).some((id) => scope.has(id)));
  const byId = {};
  for (const a of (trace.actions || [])) byId[a.id] = a;
  let html = `<div class="event-bookend">
    <div class="event-dot"></div>
    <div class="event-text">${esc(trace.trigger.description || trace.trigger.type)}</div>
  </div>`;
  for (let i = 0; i < metas.length; i++) {
    if (i > 0) html += `<div class="data-connector"><span class="arrow">↓</span></div>`;
    html += renderMetaCard(metas[i], byId);
  }
  html += `<div class="data-connector"><span class="arrow">↓</span></div>`;
  html += `<div class="event-bookend">
    <div class="event-dot end"></div>
    <div class="event-text">${esc(trace.outcome.summary || trace.outcome.type)}</div>
  </div>`;
  return html;
}

function renderMetaCard(m, byId) {
  const acts = (m.action_ids || []).map(id => byId[id]).filter(Boolean);
  const srcLabel = { plan_declared: 'plan', turn_segmented: 'directive', intent_inferred: 'inferred' }[m.source] || m.source || '';
  const statusClass = { completed: 'ok', partial: 'warn', abandoned: 'err' }[m.status] || '';
  const nGaps = (m.residual_ids || []).length;
  // Click drills into this one step (shows only its actions); see focusMeta/renderFlow.
  let h = `<div class="meta-card" onclick="focusMeta('${esc(m.id)}')">`;
  h += `<div class="meta-head">
    <span class="meta-id">${esc(m.id)}</span>
    <span class="meta-title">${esc(m.title)}</span>
    ${m.status ? `<span class="meta-status ${statusClass}">${esc(m.status)}</span>` : ''}
    ${srcLabel ? `<span class="meta-source ${esc(m.source)}">${esc(srcLabel)}</span>` : ''}
    ${nGaps ? `<span class="meta-gaps" title="declared residuals">⚠ ${nGaps}</span>` : ''}
    <span class="meta-count">${acts.length} action${acts.length !== 1 ? 's' : ''}</span>
    <span class="meta-caret">›</span>
  </div>`;
  if (m.intent) h += `<div class="meta-intent">${esc(m.intent)}</div>`;
  if (m.outcome) h += `<div class="meta-outcome">\u2192 ${esc(m.outcome)}</div>`;
  h += `</div>`;
  return h;
}

// One action \u2192 one full card (used for singleton steps and gateways/reasoning).
function actionCardHTML(a, vgByAction) {
  const isGW = a.category === 'gateway';
  const isReasoning = a.category === 'reasoning';
  const cardClass = isGW ? ' gateway-card' : isReasoning ? ' reasoning-card' : '';
  let html = `<div class="action-card${cardClass}" data-action-id="${a.id}" onclick="selectAction(${a.id})">`;
  html += `<div class="card-top">
    <span class="card-icon">${isGW ? '\u{25C7}' : activityIcon(a.type)}</span>
    <span class="card-num">#${a.id}</span>
    <span class="card-label">${esc(a.label)}</span>
  </div>`;
  html += `<div class="card-rationale">${esc(a.rationale)}</div>`;

  if (isGW && a.options) {
    html += `<div class="gw-options">`;
    for (const o of a.options) {
      html += `<div class="gw-opt ${o.chosen ? 'chosen' : ''}"><div class="gw-bullet"></div> ${esc(o.label)}`;
      if (!o.chosen && o.rejected_because) html += ` <span class="gw-opt-reason">(${esc(o.rejected_because)})</span>`;
      html += `</div>`;
    }
    html += `</div>`;
  }

  if (a.formalization) {
    html += `<span class="card-status-badge ${a.formalization.status}">${a.formalization.status}</span>`;
    html += `<div class="card-reasoning-preview iml">${highlightIML(truncate(a.formalization.iml_code, 80))}</div>`;
  }
  if (a.vg_defined) {
    if (a.vg_defined.properties && a.vg_defined.properties.length) {
      html += renderPropTags(a.vg_defined.properties, 3);
    } else {
      html += `<div class="card-reasoning-preview vg-src">${highlightIML(truncate(a.vg_defined.src, 80))}</div>`;
    }
  }
  if (a.vg_result) {
    html += `<span class="card-status-badge ${a.vg_result.status}">${a.vg_result.status}</span>`;
    if (a.vg_result.result?.proved?.properties) {
      html += renderPropTags(a.vg_result.result.proved.properties, 3);
    } else if (a.vg_result.result?.sat) {
      const src = a.vg_result.result.sat.model.src;
      html += `<div class="card-reasoning-preview result-sat">${esc(truncate(src, 80))}</div>`;
    }
  }
  if (a.decomposition) {
    const nRegions = a.decomposition.regions?.length ?? 0;
    html += `<span class="card-status-badge transparent">${nRegions} region${nRegions !== 1 ? 's' : ''}${a.decomposition.complete ? ' — complete' : ''}</span>`;
  }
  if (a.generated_tests) {
    const nTests = a.generated_tests.tests?.length ?? a.generated_tests.count ?? 0;
    html += `<span class="card-status-badge transparent">${nTests} test${nTests !== 1 ? 's' : ''} generated</span>`;
  }

  // Show a result line only when it SAYS something — "completed" is on every action and is pure noise.
  if (a.result_summary && a.result_summary !== 'completed') {
    html += `<div class="card-result-summary">${esc(a.result_summary)}</div>`;
  }

  const ins = a.inputs || [], outs = a.outputs || [];
  if (ins.length || outs.length) {
    html += `<div class="card-data">`;
    for (const i of ins) html += `<span class="cd-tag cd-in" title="${esc(i)}">← ${esc(dagShortName(i))}</span>`;
    for (const o of outs) html += `<span class="cd-tag cd-out" title="${esc(o)}">${esc(dagShortName(o))} \u2192</span>`;
    html += `</div>`;
  }

  const avgs = vgByAction[a.id] || [];
  if (avgs.length) {
    html += `<div class="card-vgs">`;
    for (const vg of avgs) {
      html += `<span class="card-vg-dot ${vg.status}" onclick="event.stopPropagation();openModal('vg','mvg-${vg.goal_id}')" title="${esc(vg.description)}">VG${vg.goal_id} ${vg.status}</span>`;
    }
    html += `</div>`;
  }

  html += `</div>`;
  return html;
}

// A run of same-rationale actions \u2192 one step card: rationale once, actions as rows.
function stepGroupHTML(items) {
  const first = items[0], last = items[items.length - 1];
  let html = `<div class="action-card step-group" data-action-id="${first.id}" onclick="selectAction(${first.id})">`;
  html += `<div class="card-top">
    <span class="card-icon">${activityIcon(first.type)}</span>
    <span class="card-num">#${first.id}–#${last.id}</span>
    <span class="card-label">${esc(first.label)}</span>
    <span class="step-count">${items.length}×</span>
  </div>`;
  html += `<div class="card-rationale">${esc(first.rationale)}</div>`;
  html += `<div class="step-sublist">`;
  for (const a of items) {
    const res = a.result_summary || '';
    const isErr = res.startsWith('ERROR');
    html += `<div class="step-subrow" onclick="event.stopPropagation();selectAction(${a.id})">
      <span class="sr-icon">${activityIcon(a.type)}</span>
      <span class="sr-id">#${a.id}</span>
      <span class="sr-label">${esc(a.label)}</span>
      ${res ? `<span class="sr-result${isErr ? ' err' : ''}">${esc(truncate(res, 70))}</span>` : ''}
    </div>`;
  }
  html += `</div></div>`;
  return html;
}

// ============================================================
// Helpers
// ============================================================
function truncate(s, n) { return s && s.length > n ? s.slice(0, n) + '...' : s || ''; }

function renderPropTags(props, max) {
  const show = props.slice(0, max);
  const overflow = props.length - max;
  let html = `<div style="margin-top:6px;display:flex;flex-wrap:wrap;gap:3px;">`;
  for (const p of show) {
    const st = p.status;
    const icon = st === 'proved' ? '\u2705' : st === 'pending' ? '\u23F3' : '\u274C';
    const stClass = st === 'pending' ? 'prop-tag-pending' : st === 'proved' ? 'prop-tag-proved' : 'prop-tag-refuted';
    html += `<span class="${stClass}" style="font-size:9px;padding:1px 5px;border-radius:3px;font-family:'SF Mono','Fira Code',monospace;">${icon} ${esc(p.name.replace(/^prop_/,'').replace(/_/g,' '))}</span>`;
  }
  if (overflow > 0) {
    html += `<span style="font-size:9px;padding:1px 5px;border-radius:3px;background:#1e293b;border:1px solid #334155;color:#94a3b8;">+${overflow} more</span>`;
  }
  html += `</div>`;
  return html;
}

function formatProof(pp, properties) {
  if (!pp && !properties) return '';

  // Structured properties list
  if (properties && properties.length) {
    let html = '';
    if (pp) html += `<div style="font-size:12px;color:#94a3b8;margin-bottom:8px;">${esc(pp)}</div>`;
    html += `<div class="proof-table">`;
    // Header
    html += `<div class="proof-hdr">
      <span class="proof-hdr-icon"></span>
      <span class="proof-hdr-name">Property</span>
      <span class="proof-hdr-status">Status</span>
    </div>`;
    for (const p of properties) {
      const st = p.status;
      const icon = st === 'proved' ? '\u2705' : st === 'pending' ? '\u23F3' : '\u274C';
      const stClass = st === 'proved' ? 'clr-green' : st === 'pending' ? 'clr-pending' : 'clr-red';
      html += `<div class="proof-row">
        <div class="proof-row-main">
          <span class="proof-row-icon">${icon}</span>
          <span class="proof-row-name ${stClass}">
            ${esc(p.name)}${p.note ? `<span class="proof-row-note">(${esc(p.note)})</span>` : ''}
          </span>
          <span class="proof-row-badge status-${st}">${esc(st)}</span>
        </div>
        ${p.src ? `<div class="proof-row-src">${highlightIMLSmart(p.src)}</div>` : ''}
      </div>`;
    }
    html += `</div>`;
    return html;
  }

  // Fallback: render as IML-highlighted code block
  return `<div class="dp-code-block proof">${highlightIML(pp)}</div>`;
}

// ============================================================
// IML syntax highlighter
// ============================================================
const IML_KEYWORDS = new Set([
  'let','in','if','then','else','match','with','fun','function',
  'type','and','rec','of','begin','end','module','struct','sig',
  'val','open','include','when','as','do','done','for','to',
  'downto','while','try','exception','external','mutable',
  'nonrec','private','virtual','class','method','inherit',
  'new','object','constraint','assert','lazy','effect'
]);
const IML_VERIFY_KW = new Set([
  'verify','instance','theorem','lemma','axiom'
]);
const IML_BOOLEANS = new Set(['true','false']);

function highlightIML(code) {
  if (!code) return '';
  // Tokenize with regex, process in order
  // Order matters: comments first, then strings, then others
  const tokens = [];
  const re = /(\(\*[\s\S]*?\*\))|("(?:[^"\\]|\\.)*")|(\{l\|[\s\S]*?\|l\})|(\[\@\@?\@?[^\]]*\])|([A-Z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)*)|(\b[a-z_][a-z0-9_']*\b)|(\b\d[\d_]*(?:\.[\d_]*)?(?:[eE][+-]?\d[\d_]*)?\b)|(==>|<>|>=|<=|->|::|&&|\|\||[=+\-*/<>|:;,\.\(\)\[\]\{\}~!@#\^&])/g;

  let last = 0;
  let match;
  const parts = [];

  while ((match = re.exec(code)) !== null) {
    // Text before this match (whitespace, etc.)
    if (match.index > last) {
      parts.push(esc(code.slice(last, match.index)));
    }
    last = match.index + match[0].length;

    const text = match[0];

    if (match[1]) {
      // Comment (* ... *)
      parts.push(`<span class="iml-comment">${esc(text)}</span>`);
    } else if (match[2]) {
      // String "..."
      parts.push(`<span class="iml-str">${esc(text)}</span>`);
    } else if (match[3]) {
      // Quoted string {l|...|l}
      parts.push(`<span class="iml-str">${esc(text)}</span>`);
    } else if (match[4]) {
      // Attribute [@@...]
      parts.push(`<span class="iml-attr">${esc(text)}</span>`);
    } else if (match[5]) {
      // Capitalized identifier = type constructor or module
      const t = text;
      if (t.includes('.')) {
        // Module path: Module.func or Module.Type
        const dotIdx = t.lastIndexOf('.');
        const modPart = t.slice(0, dotIdx + 1);
        const rest = t.slice(dotIdx + 1);
        const restClass = rest[0] === rest[0].toUpperCase() ? 'iml-type' : 'iml-fn';
        parts.push(`<span class="iml-module">${esc(modPart)}</span><span class="${restClass}">${esc(rest)}</span>`);
      } else {
        parts.push(`<span class="iml-type">${esc(t)}</span>`);
      }
    } else if (match[6]) {
      // Lowercase identifier
      const word = text;
      if (IML_VERIFY_KW.has(word)) {
        parts.push(`<span class="iml-kw-verify">${esc(word)}</span>`);
      } else if (IML_KEYWORDS.has(word)) {
        parts.push(`<span class="iml-kw">${esc(word)}</span>`);
      } else if (IML_BOOLEANS.has(word)) {
        parts.push(`<span class="iml-bool">${esc(word)}</span>`);
      } else {
        parts.push(`<span class="iml-param">${esc(word)}</span>`);
      }
    } else if (match[7]) {
      // Number
      parts.push(`<span class="iml-num">${esc(text)}</span>`);
    } else if (match[8]) {
      // Operator / punctuation
      parts.push(`<span class="iml-op">${esc(text)}</span>`);
    }
  }

  // Remaining text
  if (last < code.length) {
    parts.push(esc(code.slice(last)));
  }

  return parts.join('');
}

// Context-aware: detect let-bound function names and highlight them
function highlightIMLSmart(code) {
  // First pass: collect function names from let bindings
  const fnNames = new Set();
  const letRe = /\blet\s+(?:rec\s+)?([a-z_][a-z0-9_']*)/g;
  let m;
  while ((m = letRe.exec(code)) !== null) fnNames.add(m[1]);

  // Run base highlighter
  let html = highlightIML(code);

  // Second pass: promote known function names from iml-param to iml-fn
  for (const fn of fnNames) {
    // Only replace exact matches in iml-param spans
    const paramSpan = `<span class="iml-param">${esc(fn)}</span>`;
    const fnSpan = `<span class="iml-fn">${esc(fn)}</span>`;
    html = html.split(paramSpan).join(fnSpan);
  }

  return html;
}

// ============================================================
// Python syntax highlighter
// ============================================================
const PY_KEYWORDS = new Set([
  'def','class','if','elif','else','for','while','return','yield',
  'import','from','as','with','try','except','finally','raise',
  'pass','break','continue','lambda','del','global','nonlocal',
  'async','await','in','not','and','or','is','assert'
]);
const PY_BUILTINS = new Set([
  'print','len','range','int','str','float','bool','list','dict',
  'set','tuple','type','isinstance','hasattr','getattr','setattr',
  'enumerate','zip','map','filter','sorted','reversed','any','all',
  'min','max','sum','abs','round','open','super','property',
  'staticmethod','classmethod','ValueError','TypeError','KeyError',
  'RuntimeError','Exception','None'
]);
const PY_BOOLEANS = new Set(['True','False','None']);

function highlightPython(code) {
  if (!code) return '';
  const re = /(#[^\n]*)|("""[\s\S]*?"""|'''[\s\S]*?''')|("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|(@\w+)|\b([A-Z]\w*)\b|\b([a-z_]\w*)\b|\b(\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?)\b|(==|!=|<=|>=|->|:|\*\*|[=+\-*/<>|&^~%!,\.\(\)\[\]\{\}])/g;
  const parts = [];
  let last = 0, m;
  while ((m = re.exec(code)) !== null) {
    if (m.index > last) parts.push(esc(code.slice(last, m.index)));
    last = m.index + m[0].length;
    const t = m[0];
    if (m[1]) parts.push(`<span class="py-comment">${esc(t)}</span>`);
    else if (m[2]) parts.push(`<span class="py-str">${esc(t)}</span>`);
    else if (m[3]) parts.push(`<span class="py-str">${esc(t)}</span>`);
    else if (m[4]) parts.push(`<span class="py-dec">${esc(t)}</span>`);
    else if (m[5]) {
      if (PY_BOOLEANS.has(t)) parts.push(`<span class="py-bool">${esc(t)}</span>`);
      else parts.push(`<span class="py-cls">${esc(t)}</span>`);
    }
    else if (m[6]) {
      if (t === 'self') parts.push(`<span class="py-self">${esc(t)}</span>`);
      else if (PY_KEYWORDS.has(t)) parts.push(`<span class="py-kw">${esc(t)}</span>`);
      else if (PY_BUILTINS.has(t)) parts.push(`<span class="py-builtin">${esc(t)}</span>`);
      else parts.push(`<span class="py-param">${esc(t)}</span>`);
    }
    else if (m[7]) parts.push(`<span class="py-num">${esc(t)}</span>`);
    else if (m[8]) parts.push(`<span class="py-op">${esc(t)}</span>`);
  }
  if (last < code.length) parts.push(esc(code.slice(last)));
  // Promote def-bound names to function highlights
  let html = parts.join('');
  const fnRe = /\bdef\b\s+<span class="py-param">(\w+)<\/span>/g;
  html = html.replace(fnRe, (_, name) =>
    `<span class="py-kw">def</span> <span class="py-fn">${name}</span>`
  );
  return html;
}

// ============================================================
// TypeScript syntax highlighter
// ============================================================
const TS_KEYWORDS = new Set([
  'function','const','let','var','if','else','for','while','return',
  'import','from','export','default','class','extends','implements',
  'new','this','super','try','catch','finally','throw','typeof',
  'instanceof','in','of','switch','case','break','continue',
  'async','await','yield','void','delete','do','enum','interface',
  'type','as','readonly','abstract','declare','namespace','module',
  'keyof','infer','never','unknown','any','is'
]);
const TS_BUILTINS = new Set([
  'console','Math','JSON','Array','Object','String','Number',
  'Boolean','Promise','Map','Set','Date','Error','RegExp',
  'undefined','null','NaN','Infinity','parseInt','parseFloat',
  'true','false','describe','it','expect','test','beforeEach',
  'afterEach'
]);
const TS_BOOLEANS = new Set(['true','false','null','undefined']);

function highlightTypeScript(code) {
  if (!code) return '';
  const re = /(\/\/[^\n]*|\/\*[\s\S]*?\*\/)|(`(?:[^`\\]|\\.|\$\{[^}]*\})*`)|("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|(@\w+)|\b([A-Z]\w*)\b|\b([a-z_$]\w*)\b|\b(\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?)\b|(===|!==|==|!=|<=|>=|=>|&&|\|\||[=+\-*/<>|&^~%!?:,\.\(\)\[\]\{\};])/g;
  const parts = [];
  let last = 0, m;
  while ((m = re.exec(code)) !== null) {
    if (m.index > last) parts.push(esc(code.slice(last, m.index)));
    last = m.index + m[0].length;
    const t = m[0];
    if (m[1]) parts.push(`<span class="ts-comment">${esc(t)}</span>`);
    else if (m[2]) parts.push(`<span class="ts-str">${esc(t)}</span>`);
    else if (m[3]) parts.push(`<span class="ts-str">${esc(t)}</span>`);
    else if (m[4]) parts.push(`<span class="ts-kw">${esc(t)}</span>`);
    else if (m[5]) {
      if (TS_BOOLEANS.has(t)) parts.push(`<span class="ts-bool">${esc(t)}</span>`);
      else parts.push(`<span class="ts-type">${esc(t)}</span>`);
    }
    else if (m[6]) {
      if (t === 'this') parts.push(`<span class="ts-kw" style="font-style:italic;">${esc(t)}</span>`);
      else if (TS_KEYWORDS.has(t)) parts.push(`<span class="ts-kw">${esc(t)}</span>`);
      else if (TS_BUILTINS.has(t)) parts.push(`<span class="ts-fn">${esc(t)}</span>`);
      else parts.push(`<span class="ts-param">${esc(t)}</span>`);
    }
    else if (m[7]) parts.push(`<span class="ts-num">${esc(t)}</span>`);
    else if (m[8]) parts.push(`<span class="ts-op">${esc(t)}</span>`);
  }
  if (last < code.length) parts.push(esc(code.slice(last)));
  let html = parts.join('');
  const fnRe = /\b(function)\b\s+<span class="ts-param">(\w+)<\/span>/g;
  html = html.replace(fnRe, (_, kw, name) =>
    `<span class="ts-kw">${kw}</span> <span class="ts-fn">${name}</span>`
  );
  return html;
}

// ============================================================
// Language-aware code highlighter dispatch
// ============================================================
function highlightCode(code, language) {
  if (!code) return '';
  const lang = (language || '').toLowerCase();
  if (lang === 'python' || lang === 'py') return highlightPython(code);
  if (lang === 'typescript' || lang === 'ts') return highlightTypeScript(code);
  if (lang === 'iml') return highlightIMLSmart(code);
  return esc(code); // fallback
}

// ============================================================
// Action selection -> detail panel
// ============================================================
let _selectedActionId = null;

function selectAction(actionId) {
  _selectedActionId = actionId;
  document.querySelectorAll('.action-card.selected').forEach(c => c.classList.remove('selected'));
  const card = document.querySelector(`.action-card[data-action-id="${actionId}"]`);
  if (card) card.classList.add('selected');

  const d = traceData.actions.find(a => a.id === actionId);
  if (!d) return;
  const dp = document.getElementById('detailPanel');
  let html = '';

  // Header + rationale (always)
  const icon = d.category === 'gateway' ? '\u{25C7}' : activityIcon(d.type);
  if (d.category === 'gateway') {
    html += `<div class="detail-section"><h3>Decision</h3><p>${esc(d.label)}</p></div>`;
    html += `<div class="detail-section"><p class="label">Rationale</p><p>${esc(d.rationale || d.detail)}</p></div>`;
    if (d.options) {
      html += `<div class="detail-section"><p class="label">Options</p>`;
      for (const o of d.options) html += `<div class="option-row ${o.chosen ? 'chosen' : ''}">${esc(o.label)}</div>`;
      html += `</div>`;
    }
  } else {
    html += `<div class="detail-section"><h3>${esc(d.type)}</h3><p>${esc(d.label)}</p></div>`;
    html += `<div class="detail-section"><p class="label">Rationale</p><p>${esc(d.rationale)}</p></div>`;
    if (d.detail) html += `<div class="detail-section"><p class="label">Detail</p><p>${esc(d.detail)}</p></div>`;
  }

  // ---- Formalization detail ----
  if (d.formalization) {
    const f = d.formalization;
    html += `<div class="detail-section">
      <p class="label">Formalization</p>
      <span class="dp-status ${f.status}">${f.status}</span>`;
    // Only when there IS a source side. An authored/spec model has no "before" - it was written as IML,
    // not formalized from code - and drawing the header anyway produced a labelled empty box reading
    // "Source ()" above the model, which reads as missing data rather than as absent by nature.
    if (f.src_code) {
      html += `<p class="label" style="margin-top:8px;">Source (${esc(f.src_lang)})</p>
        <div class="dp-code-block src">${highlightCode(f.src_code, f.src_lang)}</div>`;
      html += `<div class="dp-arrow-label">\u2193 formalized to IML</div>`;
    }
    html += `<div class="dp-code-block iml">${highlightIMLSmart(f.iml_code)}</div>`;
    // Symbols omitted — the IML source is the authoritative listing
    html += `</div>`;
  }

  // ---- VG definition detail ----
  if (d.vg_defined) {
    const vg = d.vg_defined;
    html += `<div class="detail-section">
      <p class="label">Property Defined <span style="color:#94a3b8;text-transform:lowercase;font-weight:400;">(${esc(vg.kind)})</span></p>
      <p style="font-size:13px;color:var(--text-primary);margin-bottom:6px;">${esc(vg.description)}</p>`;
    if (vg.properties && vg.properties.length) {
      html += formatProof(null, vg.properties);
    } else {
      html += `<div class="dp-code-block vg-src">${highlightIMLSmart(vg.src)}</div>`;
    }
    html += `</div>`;
  }

  // ---- VG result detail ----
  if (d.vg_result) {
    const vr = d.vg_result;
    html += `<div class="detail-section">
      <p class="label">Verification Result</p>
      <span class="dp-status ${vr.status}">${vr.status}</span>`;
    // WHAT was verified. The goal lives on the `DefineVG` action, so opening the VERIFY step showed a
    // status badge and nothing else - a reader could see that something was undecided without being
    // able to see what. The result names its goal artifact, so resolve and show it here.
    if (!d.vg_defined && vr.goal_artifact_id) {
      const g = (traceData?.artifacts || []).find(a => a.artifact_id === vr.goal_artifact_id);
      if (g?.payload?.src || g?.payload?.description) {
        html += `<p style="font-size:10px;color:#64748b;text-transform:uppercase;margin-top:6px;">Goal</p>`;
        html += g.payload.src
          ? `<div class="dp-code-block vg-src">${highlightIMLSmart(g.payload.src)}</div>`
          : `<p style="font-size:13px;">${esc(g.payload.description)}</p>`;
      }
    }
    // An UNKNOWN had no branch at all, so the one thing a reader needs from it - WHY the engine stopped,
    // which decides whether to add a lemma, bound the search, or go looking for the input - was dropped.
    if (vr.result?.unknown && (vr.result.unknown.reason || vr.result.unknown.verified_upto != null)) {
      html += `<p style="font-size:10px;color:#64748b;text-transform:uppercase;margin-top:6px;">Why it stopped</p>`;
      html += `<p style="font-size:13px;color:var(--text-primary);">${esc(vr.result.unknown.reason || '')}`
        + (vr.result.unknown.verified_upto != null
            ? ` <span style="color:var(--text-secondary);">(held to depth ${esc(String(vr.result.unknown.verified_upto))})</span>` : '')
        + `</p>`;
    }
    if (vr.result?.proved) {
      html += formatProof(vr.result.proved.proof_pp, vr.result.proved.properties);
    }
    if (vr.result?.sat) {
      html += `<p style="font-size:10px;color:#64748b;text-transform:uppercase;margin-top:6px;">Instance found</p>`;
      html += `<div class="dp-code-block instance">${esc(vr.result.sat.model.src)}</div>`;
    }
    if (vr.result?.refuted) {
      html += `<p style="font-size:10px;color:#64748b;text-transform:uppercase;margin-top:6px;">Counterexample</p>`;
      const ce = typeof vr.result.refuted === 'string' ? vr.result.refuted
        : (vr.result.refuted.counterexample || vr.result.refuted);
      html += counterexampleHtml(ce);
    }
    html += `</div>`;
  }

  // ---- Decomposition detail ----
  if (d.decomposition) {
    const dec = d.decomposition;
    html += `<div class="detail-section">
      <p class="label">Edge Cases (Region Decomposition): <span class="clr-purple" style="font-family:'SF Mono','Fira Code',monospace;text-transform:none;">${esc(dec.target_function)}</span></p>
      <span class="dp-status transparent">${dec.regions.length} region${dec.regions.length !== 1 ? 's' : ''}${dec.complete ? ' \u2014 complete' : ''}</span>
      <div id="dp-treemap-${d.id}"></div>
    </div>`;
    // Deferred treemap rendering after DOM update \u2014 the same region map used in the Decomposition view.
    requestAnimationFrame(() => {
      const vc = document.getElementById('dp-treemap-' + d.id);
      if (vc) {
        const pw = (vc.closest('.detail-panel')?.clientWidth - 40) || 380;
        _regionPreviewTreemap(vc, _decompCells(dec), Math.max(280, pw), 200);
      }
    });
  }

  // ---- Generated tests detail ----
  if (d.generated_tests) {
    const gt = d.generated_tests;
    const gtLabel = gt.function ? esc(gt.function) + (gt.language ? ` (${esc(gt.language)})` : '') : esc(gt.summary || `${gt.count ?? 0} tests`);
    html += `<div class="detail-section">
      <p class="label">Generated Tests: <span class="clr-purple" style="font-family:'SF Mono','Fira Code',monospace;text-transform:none;">${gtLabel}</span></p>`;
    for (const t of (gt.tests || [])) {
      html += `<div class="dp-test-item" onclick="this.querySelector('.dp-code-block')?.classList.toggle('collapsed')">
        <div class="dp-test-name">${esc(t.name)}</div>
        <div class="dp-test-meta">R${t.region_index + 1}: ${(t.constraints || []).join(' AND ')} \u2192 expected: ${esc(String(t.expected))}</div>
        <div class="dp-code-block test-code">${highlightCode(t.code, gt.language)}</div>
      </div>`;
    }
    html += `</div>`;
  }

  // ---- Data flow ---- (each input/output is an artifact; make it clickable to open/navigate)
  const dtagLinks = (names, ids) => names.map((n, i) => {
    const id = (ids && ids[i] != null) ? ids[i] : n;
    return `<span class="dtag dtag-link" style="cursor:pointer;color:var(--accent);" title="Open ${esc(String(n))}" onclick="event.stopPropagation();openArtifactRef('${esc(String(id))}')">${esc(dagShortName(n))}</span>`;
  }).join(' ');
  if (d.inputs?.length) html += `<div class="detail-section"><p class="label">Inputs</p>${dtagLinks(d.inputs, d._original_inputs)}</div>`;
  if (d.outputs?.length) html += `<div class="detail-section"><p class="label">Outputs</p>${dtagLinks(d.outputs, d._original_outputs)}</div>`;

  // ---- Execution metadata (v1.1) ----
  if (d.execution) {
    const ex = d.execution;
    html += `<div class="detail-section"><p class="label">Execution</p><div class="dp-exec-meta">`;
    if (ex.tool) html += `<span>${esc(ex.tool)}</span>`;
    if (ex.version) html += `<span>v${esc(ex.version)}</span>`;
    if (ex.duration_ms != null) html += `<span>${ex.duration_ms}ms</span>`;
    if (ex.determinism) html += `<span>${esc(ex.determinism)}</span>`;
    if (ex.cost != null) html += `<span>cost: ${ex.cost}</span>`;
    html += `</div></div>`;
  }

  // ---- Evidence ----
  if (d.evidence?.length) {
    html += `<div class="detail-section"><p class="label">Evidence</p>`;
    for (const e of d.evidence) html += `<div class="evidence-item">${esc(e.type)}: ${esc(e.ref)}</div>`;
    html += `</div>`;
  }

  // ---- Observations (v1.1) ----
  if (d.observations?.length) {
    html += `<div class="detail-section"><p class="label">Observations</p>`;
    for (const obs of d.observations) {
      html += `<div class="dp-observation"><p>${esc(obs.statement)}</p>`;
      if (obs.confidence) html += `<span class="dp-obs-confidence">${esc(obs.confidence)}</span>`;
      html += `</div>`;
    }
    html += `</div>`;
  }

  dp.innerHTML = `<button class="dp-close" onclick="closeDetail()" aria-label="Close details" title="Close">×</button><h2>${icon} Action #${d.id}</h2>` + html;
  // Collapse-when-empty: opening a detail reveals the panel (hidden by default so the flow gets full width).
  document.getElementById('view-flow')?.classList.add('detail-open');
}

// Close the detail panel and clear the selection — returns the flow to full width.
function closeDetail() {
  _selectedActionId = null;
  document.querySelectorAll('.action-card.selected').forEach((c) => c.classList.remove('selected'));
  document.getElementById('view-flow')?.classList.remove('detail-open');
}

// ============================================================
// Lineage tracing
// ============================================================

function buildOutputIndex() {
  // Map: output name/ID \u2192 action that produces it
  // Use original artifact IDs for v1.1, display names for v1.0
  const idx = {};
  for (const a of (traceData?.actions || [])) {
    const outs = a._original_outputs || a.outputs || [];
    for (const o of outs) {
      idx[o] = a;
    }
    // Also index by display name for v1.0 compatibility
    if (a._original_outputs) {
      for (const o of (a.outputs || [])) {
        if (!idx[o]) idx[o] = a;
      }
    }
  }
  return idx;
}

function traceLineage(actionId) {
  const outputIdx = buildOutputIndex();
  const actions = traceData?.actions || [];
  const target = actions.find(a => a.id === actionId);
  if (!target) return [];

  // BFS backwards through data dependencies
  const visited = new Set();
  const chain = [];
  const queue = [target];

  while (queue.length) {
    const current = queue.shift();
    if (visited.has(current.id)) continue;
    visited.add(current.id);
    chain.push(current);

    // Use original artifact IDs for v1.1
    const inputs = current._original_inputs || current.inputs || [];
    for (const inp of inputs) {
      const producer = outputIdx[inp];
      if (producer && !visited.has(producer.id)) {
        queue.push(producer);
      }
    }
  }

  // Reverse so earliest dependency comes first
  return chain.reverse();
}

// ============================================================
// Top-level view switcher
// ============================================================
function switchView(view) {
  // Match button by data-view or text content
  document.querySelectorAll('.view-switcher button').forEach(b => {
    const bView = b.getAttribute('onclick')?.match(/switchView\('(\w+)'\)/)?.[1];
    b.classList.toggle('active', bView === view);
  });
  document.querySelectorAll('.top-view').forEach(v => v.classList.remove('active'));
  document.getElementById('view-' + view).classList.add('active');
  if (view === 'grade') renderGradeView();
  if (view === 'goals') renderGoalsView();
  if (view === 'lineage') renderLineageView();
  if (view === 'dag') renderDAGView();
  if (view === 'funnel') renderFunnelView();
  if (view === 'policy') renderPolicyView();
}

// ============================================================
// Lineage view — lists all artifacts with dependency chains
// ============================================================
function collectArtifacts() {
  const actions = traceData?.actions || [];
  const groups = {
    formalizations: { label: 'Formal Model', icon: '\u{1F4D0}', items: [] },
    verifications: { label: 'Verification Results', icon: '\u{2696}\uFE0F', items: [] },
    decompositions: { label: 'Edge Cases (Region Decomposition)', icon: '\u{1F9E9}', items: [] },
    tests: { label: 'Generated Tests', icon: '\u{1F9EA}', items: [] },
    changes: { label: 'Code Changes', icon: '\u{270F}\uFE0F', items: [] },
    commits: { label: 'Commits', icon: '\u{1F4BE}', items: [] },
  };

  for (const a of actions) {
    if (a.formalization) {
      groups.formalizations.items.push({
        action: a,
        label: a.label,
        badge: a.formalization.status,
        meta: (a.formalization.symbols || []).join(', ')
      });
    }
    if (a.vg_result) {
      groups.verifications.items.push({
        action: a,
        label: a.label,
        badge: a.vg_result.status,
        meta: a.vg_result.result?.proved?.properties ? a.vg_result.result.proved.properties.length + ' properties' : ''
      });
    }
    if (a.decomposition) {
      groups.decompositions.items.push({
        action: a,
        label: 'Decomposed function: ' + a.decomposition.target_function,
        badge: a.decomposition.complete ? 'complete' : 'partial',
        meta: (a.decomposition.regions?.length ?? 0) + ' regions'
      });
    }
    if (a.generated_tests) {
      const gt = a.generated_tests;
      groups.tests.items.push({
        action: a,
        label: gt.function ? 'Function under test: ' + gt.function : (gt.summary || 'Generated tests'),
        badge: gt.language,
        meta: (gt.tests?.length ?? gt.count ?? 0) + ' tests'
      });
    }
    if (a.type === 'EditFile' || a.type === 'CreateFile' || a.type === 'DeleteFile') {
      groups.changes.items.push({ action: a, label: a.label, meta: a.detail || '' });
    }
    if (a.type === 'GitCommit') {
      groups.commits.items.push({ action: a, label: a.label, meta: '' });
    }
  }

  return Object.values(groups).filter(g => g.items.length > 0);
}

function renderLineageChain(chain, targetId) {
  let html = `<div class="lineage-chain-title">${chain.length} step${chain.length !== 1 ? 's' : ''} in dependency chain</div>`;
  html += `<div class="lineage-chain">`;
  for (let i = 0; i < chain.length; i++) {
    const a = chain[i];
    const isTarget = a.id === targetId;
    const icon = a.category === 'gateway' ? '\u{25C7}' : activityIcon(a.type);

    const sharedData = (a.outputs || []).filter(o => {
      for (let j = i + 1; j < chain.length; j++) {
        if ((chain[j].inputs || []).includes(o)) return true;
      }
      return false;
    });

    html += `<div class="lineage-step ${isTarget ? 'current' : ''}" onclick="switchView('flow');selectAction(${a.id})">
      <span class="ls-icon">${icon}</span>
      <span class="ls-id">#${a.id}</span>
      <div class="ls-body">
        <div class="ls-label">${esc(a.label)}</div>
        <div class="ls-type">${esc(a.category)} / ${esc(a.type)}</div>
        ${sharedData.length ? `<div class="ls-data">${sharedData.map(d => `<span class="ls-data-tag">${esc(d)}</span>`).join('')}</div>` : ''}
      </div>
    </div>`;

    if (i < chain.length - 1 && sharedData.length) {
      html += `<div class="lineage-arrow">\u2193 ${sharedData.map(d => `<span style="font-family:'SF Mono','Fira Code',monospace;font-size:10px;color:var(--accent);">${esc(d)}</span>`).join(', ')}</div>`;
    } else if (i < chain.length - 1) {
      html += `<div class="lineage-arrow">\u2193</div>`;
    }
  }
  html += `</div>`;
  return html;
}

function renderLineageView() {
  const el = document.getElementById('view-lineage');
  const groups = collectArtifacts();

  if (!groups.length) {
    el.innerHTML = `<div style="padding:48px 32px;max-width:640px;margin:0 auto;text-align:center;color:var(--text-dim);">
      <div style="font-size:32px;margin-bottom:12px;opacity:.5;">◇</div>
      <div style="font-size:15px;color:var(--text);margin-bottom:8px;">No lineage in this trace yet</div>
      <p style="font-size:13px;line-height:1.6;margin:0 0 16px;">
        Lineage shows how each result traces back to what produced it. This trace records
        <em>what the agent did</em>, but the actions don't declare the artifacts they consumed or
        produced, so there's no dependency chain to follow.
      </p>
      <p style="font-size:12px;line-height:1.6;margin:0;opacity:.8;">
        Have the agent emit artifacts and wire <code>inputs</code>/<code>outputs</code> between actions
        to make the data flow visible here.
      </p>
    </div>`;
    return;
  }

  let html = '';
  for (const group of groups) {
    html += `<div class="artifact-group">`;
    html += `<div class="artifact-group-header">
      <span class="ag-icon">${group.icon}</span>
      ${esc(group.label)}
      <span class="ag-count">${group.items.length}</span>
    </div>`;

    for (const item of group.items) {
      const chain = traceLineage(item.action.id);
      const badgeClass = item.badge || '';

      html += `<div class="artifact-card" onclick="this.classList.toggle('expanded')">
        <div class="artifact-card-header">
          <span class="ac-icon">${activityIcon(item.action.type)}</span>
          <span class="ac-label">${esc(item.label)}</span>
          <span class="ac-meta">${esc(item.meta)}</span>
          ${item.badge ? `<span class="ac-badge ${badgeClass}">${esc(item.badge)}</span>` : ''}
          <span class="ac-chevron">\u25B8</span>
        </div>
        <div class="artifact-card-body">
          ${renderLineageChain(chain, item.action.id)}
        </div>
      </div>`;
    }

    html += `</div>`;
  }

  el.innerHTML = html;
}

// ============================================================
// Modal renderers
// ============================================================

// Collect VGs from inline reasoning actions
function collectVGs() {
  const vgs = [];
  for (const a of (traceData?.actions || [])) {
    if (a.vg_defined) {
      const result = traceData.actions.find(r => r.vg_result?.goal_id === a.vg_defined.goal_id);
      vgs.push({
        ...a.vg_defined,
        status: result?.vg_result?.status || 'pending',
        result: result?.vg_result?.result || null,
        defined_in: a.id,
        verified_in: result?.id || null
      });
    }
  }
  return vgs;
}

// Collect decompositions from inline reasoning actions
// Collect generated tests from inline reasoning actions
function collectTests() {
  return (traceData?.actions || []).filter(a => a.generated_tests).map(a => ({
    ...a.generated_tests,
    action_id: a.id,
    action_label: a.label,
  }));
}

// Collect formalizations
// The formal model(s) in the trace, from the Formalize action's source→IML payload. (The canonical
// artifact is IMLModel, shown as a "Formal Model" node in the DAG; this category is the rich
// translation view of the formalize step.)
function collectFormalizations() {
  return (traceData?.actions || []).filter(a => a.formalization).map(a => ({
    ...a.formalization,
    action_id: a.id,
    label: a.label
  }));
}

function renderVGModal() {
  const vgs = collectVGs();
  if (!vgs.length) return '<p style="color:#64748b">No verification goals in this trace.</p>';
  let html = '';
  for (const vg of vgs) {
    const status = vg.status || 'pending';
    let body = '';
    if (vg.src) body += `<div class="mvg-src">${highlightIMLSmart(vg.src)}</div>`;
    if (vg.result?.proved) {
      body += `<div style="font-size:10px;color:#64748b;text-transform:uppercase;margin-bottom:4px;">Proof</div>`;
      body += formatProof(vg.result.proved.proof_pp, vg.result.proved.properties);
    }
    if (vg.result?.sat) {
      body += `<div style="font-size:10px;color:#64748b;text-transform:uppercase;margin-bottom:4px;">Instance Found</div>`;
      body += `<div class="mvg-instance">${esc(vg.result.sat.model.src)}</div>`;
    }
    if (vg.result?.refuted) {
      body += `<div style="font-size:10px;color:#64748b;text-transform:uppercase;margin-bottom:4px;">Counterexample</div>`;
      const ce = typeof vg.result.refuted === 'string' ? vg.result.refuted
        : (vg.result.refuted.counterexample || vg.result.refuted);
      body += counterexampleHtml(ce);   // parsed field→value table (raw fallback), same as the node detail
    }
    const links = [];
    if (vg.defined_in) links.push(`defined in <a href="#" onclick="event.stopPropagation();closeModal();switchView('flow');selectAction(${vg.defined_in});document.querySelector('.action-card[data-action-id=&quot;${vg.defined_in}&quot;]')?.scrollIntoView({behavior:'smooth',block:'center'});" style="color:var(--accent);text-decoration:none;">#${vg.defined_in}</a>`);
    if (vg.verified_in) links.push(`verified in <a href="#" onclick="event.stopPropagation();closeModal();switchView('flow');selectAction(${vg.verified_in});document.querySelector('.action-card[data-action-id=&quot;${vg.verified_in}&quot;]')?.scrollIntoView({behavior:'smooth',block:'center'});" style="color:var(--accent);text-decoration:none;">#${vg.verified_in}</a>`);
    if (links.length) body += `<div class="mvg-meta">${links.join(' \u2022 ')}</div>`;

    const actionLinks = [];
    if (vg.defined_in) actionLinks.push(`<a href="#" onclick="event.stopPropagation();closeModal();switchView('flow');selectAction(${vg.defined_in});document.querySelector('.action-card[data-action-id=&quot;${vg.defined_in}&quot;]')?.scrollIntoView({behavior:'smooth',block:'center'});" style="color:var(--accent);text-decoration:none;font-size:10px;">#${vg.defined_in}</a>`);
    if (vg.verified_in) actionLinks.push(`<a href="#" onclick="event.stopPropagation();closeModal();switchView('flow');selectAction(${vg.verified_in});document.querySelector('.action-card[data-action-id=&quot;${vg.verified_in}&quot;]')?.scrollIntoView({behavior:'smooth',block:'center'});" style="color:var(--accent);text-decoration:none;font-size:10px;">#${vg.verified_in}</a>`);
    const actionLinksHtml = actionLinks.length ? `<span style="font-size:10px;color:var(--text-dim);margin-left:4px;">Actions ${actionLinks.join(', ')}</span>` : '';

    html += `<div class="mvg-card" id="mvg-${vg.goal_id}" onclick="this.classList.toggle('expanded')">
      <div class="mvg-header">
        <span class="mvg-kind">${esc(vg.kind || 'verify')}</span>
        <span class="mvg-desc">${esc(vg.description)}</span>
        ${actionLinksHtml}
        <span class="mvg-badge ${status}">${status}</span>
        <span class="mvg-chevron">\u25B8</span>
      </div>
      <div class="mvg-body">${body}</div>
    </div>`;
  }
  return html;
}

function copyToClipboard(text, btn) {
  navigator.clipboard.writeText(text).then(() => {
    const orig = btn.textContent;
    btn.textContent = 'Copied!';
    setTimeout(() => btn.textContent = orig, 1500);
  });
}

function renderFormalModal() {
  const formalizations = collectFormalizations();
  if (!formalizations.length) return '<p style="color:var(--text-dim)">No formalization data in this trace.</p>';
  let html = '';
  for (let i = 0; i < formalizations.length; i++) {
    const f = formalizations[i];
    if (i > 0) {
      html += `<hr style="border:none;border-top:1px solid var(--border);margin:24px 0;">`;
    }
    html += `<div style="margin-bottom:24px;">`;
    html += `<div style="display:flex;align-items:center;gap:8px;margin-bottom:12px;">
      <span style="font-size:13px;font-weight:600;color:var(--text-primary);">${esc(f.label)}</span>
      <span class="status-badge ${f.status}" style="font-size:10px;">${f.status}</span>
      <a href="#" onclick="event.preventDefault();closeModal();switchView('flow');selectAction(${f.action_id});document.querySelector('.action-card[data-action-id=&quot;${f.action_id}&quot;]')?.scrollIntoView({behavior:'smooth',block:'center'});" style="font-size:11px;color:var(--accent);text-decoration:none;margin-left:auto;">Action #${f.action_id} \u2192</a>
    </div>`;
    const srcId = 'formal-src-' + i;
    const imlId = 'formal-iml-' + i;
    html += `<div class="mformal-panes">
      <div class="mformal-pane">
        <div class="mformal-pane-header">
          Source <span class="lang">${esc(f.src_lang)}</span>
          <button class="copy-btn" onclick="event.stopPropagation();var t=document.getElementById('${srcId}');copyToClipboard(t.textContent,this)">Copy</button>
        </div>
        <pre id="${srcId}" style="display:none;">${esc(f.src_code)}</pre>
        <div class="mformal-pane-body src">${highlightCode(f.src_code, f.src_lang)}</div>
      </div>
      <div class="mformal-arrow">\u2192</div>
      <div class="mformal-pane">
        <div class="mformal-pane-header">
          IML <span class="lang">iml</span>
          <button class="copy-btn" onclick="event.stopPropagation();var t=document.getElementById('${imlId}');copyToClipboard(t.textContent,this)">Copy</button>
        </div>
        <pre id="${imlId}" style="display:none;">${esc(f.iml_code)}</pre>
        <div class="mformal-pane-body iml">${highlightIMLSmart(f.iml_code)}</div>
      </div>
    </div>`;
    // Symbols omitted — the IML source is the authoritative listing
    html += `</div>`;
  }
  return html;
}

function renderTestsModal() {
  const groups = collectTests();
  if (!groups.length) return '<p style="color:#64748b">No generated tests in this trace.</p>';
  let html = '';
  for (const g of groups) {
    html += `<div class="mtest-group">
      <div style="display:flex;align-items:center;gap:8px;margin-bottom:4px;">
        <div class="mtest-group-hdr" style="margin-bottom:0;">Function under test: <span style="font-weight:700;">${esc(g.function)}</span></div>
        ${g.action_id ? `<a href="#" onclick="event.preventDefault();closeModal();switchView('flow');selectAction(${g.action_id});document.querySelector('.action-card[data-action-id=&quot;${g.action_id}&quot;]')?.scrollIntoView({behavior:'smooth',block:'center'});" style="font-size:11px;color:var(--accent);text-decoration:none;margin-left:auto;">Action #${g.action_id} \u2192</a>` : ''}
      </div>
      <div class="mtest-group-lang">Language: ${esc(g.language)}</div>`;
    for (const t of g.tests) {
      const inputs = typeof t.inputs === 'object' ? Object.entries(t.inputs).map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(', ') : String(t.inputs);
      html += `<div class="mtest-card" onclick="this.classList.toggle('expanded')">
        <div class="mtest-header">
          <span class="mtest-name">${esc(t.name)}</span>
          <span class="mtest-region">R${t.region_index + 1}</span>
          <span class="mtest-chevron">\u25B8</span>
        </div>
        <div class="mtest-body">
          <div class="mtest-cons">${(t.constraints || []).map(c => esc(c)).join(' AND ')}</div>
          <div class="mtest-io">
            <div><div class="lbl">Inputs</div><div class="val">${esc(inputs)}</div></div>
            <div><div class="lbl">Expected</div><div class="val">${esc(String(t.expected))}</div></div>
          </div>
          <div class="mtest-code">${highlightCode(t.code, g.language)}</div>
        </div>
      </div>`;
    }
    html += `</div>`;
  }
  return html;
}

const PROP_DESCRIPTIONS = {
  research_before_edit: 'Every edit preceded by research',
  all_decisions_justified: 'All gateways have rationale',
  tests_before_commit: 'Tests run before any commit',
  tests_pass_before_commit: 'Zero test failures before commit',
  destructive_actions_confirmed: 'Deletes are user-confirmed',
  all_actions_have_rationale: 'Every action has a rationale',
  data_flow_integrity: 'All inputs traceable to prior outputs',
  goals_reference_valid_actions: 'VG action refs are valid',
  goals_reference_valid_artifacts: 'VG artifact refs are valid',
  trace_has_proper_lifecycle: 'Start event + end event present',
  files_modified_consistent: 'files_modified matches edits',
  reasoning_required_for_high_stakes_changes: 'High-stakes edits need formal reasoning',
  generated_tests_require_decomposition: 'Tests must derive from decomposition',
};

function renderPoliciesModal() {
  const policies = traceData?.policies || [];
  if (!policies.length) return '<p style="color:var(--text-dim)">No policies declared in this trace.</p>';

  const evals = traceData?.policy_evaluations || [];
  const evalMap = {};
  for (const e of evals) evalMap[e.policy_id] = e;

  const applicable = policies.filter(p => (evalMap[p.policy_id]?.status || 'unknown') !== 'not_applicable');
  const passed = evals.filter(e => e.status === 'passed').length;
  const failed = evals.filter(e => e.status === 'failed').length;
  const na = evals.filter(e => e.status === 'not_applicable').length;

  const sevLabels = { error: 'Critical', warning: 'Moderate', info: 'Informational' };
  const sevOrder = ['error', 'warning', 'info'];

  let html = `<div style="display:flex;align-items:center;gap:16px;margin-bottom:16px;">
    <div class="mprop-summary" style="color:${failed ? 'var(--red)' : 'var(--green)'};margin:0;">${passed}/${applicable.length} applicable passed${failed ? `, ${failed} failed` : ''}${na ? ` (${na} Not Applicable)` : ''}</div>
    <label style="margin-left:auto;font-size:11px;color:var(--text-muted);display:flex;align-items:center;gap:4px;cursor:pointer;">
      <input type="checkbox" id="policyModalHideNA" checked onchange="document.querySelectorAll('.mpolicy-na-row').forEach(r=>r.style.display=this.checked?'none':'')"> Hide non-applicable
    </label>
  </div>`;

  for (const sev of sevOrder) {
    const group = policies.filter(p => p.severity === sev);
    if (!group.length) continue;

    const groupApplicable = group.filter(p => (evalMap[p.policy_id]?.status || 'unknown') !== 'not_applicable').length;

    html += `<div style="margin-bottom:16px;">
      <div style="font-size:10px;font-weight:700;color:var(--text-dim);text-transform:uppercase;letter-spacing:0.06em;margin-bottom:8px;">
        ${sevLabels[sev] || sev} <span style="font-weight:400;color:var(--text-dim);">(${groupApplicable}/${group.length} applicable)</span>
      </div>`;

    for (const p of group) {
      const ev = evalMap[p.policy_id];
      const status = ev?.status || 'unknown';
      const isNA = status === 'not_applicable';
      const icon = status === 'passed' ? '\u2705' : status === 'failed' ? '\u274C' : isNA ? '\u2796' : '\u2753';
      const rowClass = isNA ? 'mpolicy-row mpolicy-na-row' : 'mpolicy-row';
      const rowStyle = isNA ? 'style="display:none;opacity:0.6;"' : '';

      html += `<div class="${rowClass}" ${rowStyle}>
        <div class="mpolicy-icon">${icon}</div>
        <div class="mpolicy-body">
          <div class="mpolicy-name">${esc(p.name)}${isNA ? ' <span style="font-size:9px;color:var(--text-dim);font-weight:400;font-family:inherit;">(non-applicable)</span>' : ''}</div>
          ${p.description ? `<div class="mpolicy-desc">${esc(p.description)}</div>` : ''}
          ${ev?.note ? `<div class="mpolicy-note">${esc(ev.note)}</div>` : ''}
        </div>
        <span class="mpolicy-severity ${p.severity || ''}">${esc(sevLabels[p.severity] || p.severity || '')}</span>
      </div>`;
    }

    html += `</div>`;
  }
  return html;
}

// ============================================================
// Residual Surface Modal (v1.5 negative space)
// ============================================================
/** Open the gaps. The one door to the residual surface that does not need a CLI-computed grade. */
// The Gaps button in the header. A thin delegate on purpose: this used to build the modal itself -
// its own title ("Gaps (7)"), its own body call - so the same panel had two doors and two names
// depending on which one you came through. One door, one name.
function openResidualsModal() { openModal('residuals'); }
window.openResidualsModal = openResidualsModal;
// Inline `onclick` handlers reach these at global scope in the browser; the desktop and the tests
// evaluate this file inside a function, where a bare declaration would not escape.
window.openModal = openModal;
window.closeModal = closeModal;
window.switchView = switchView;

function renderResidualsModal() {
  const residuals = traceData?.residuals || [];
  if (!residuals.length) return '<p style="color:var(--text-dim)">No gaps declared - a record with no declared gaps is suspicious, not clean.</p>';
  const openCount = residuals.filter((r) => (r.status || 'open') === 'open').length;
  return `<div class="mprop-summary" style="margin:0 0 6px;">${residuals.length} declared &middot; ${openCount} open</div>`
    + `<p style="color:var(--text-dim);font-size:11px;margin:0 0 16px;">What the trace did <b>not</b> establish &mdash; assumptions, unverified claims, out-of-scope items, limitations, and open questions.</p>`
    + _gapsBySeverity(residuals).map(_gapCard).join('');
}

// ============================================================
// Reference Models Modal
// ============================================================
function renderRefModelsModal() {
  const models = traceData?.reference_models || [];
  if (!models.length) return '<p style="color:var(--text-dim)">No reference models in this trace.</p>';

  const policies = traceData?.policies || [];
  const evals = traceData?.policy_evaluations || [];
  const evalMap = {};
  for (const e of evals) evalMap[e.policy_id] = e;

  let html = '';
  for (let i = 0; i < models.length; i++) {
    const m = models[i];
    if (i > 0) html += `<hr style="border:none;border-top:1px solid var(--border);margin:24px 0;">`;

    // Find policies that reference this model
    const linkedPolicies = policies.filter(p => p.reference_model_id === m.reference_model_id);

    html += `<div style="margin-bottom:24px;">`;

    // Header
    html += `<div style="display:flex;align-items:flex-start;gap:12px;margin-bottom:14px;">
      <div style="flex:1;">
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:4px;">
          <span style="font-size:16px;font-weight:700;color:var(--text-primary);">${esc(m.name)}</span>
          ${m.version ? `<span class="version-badge">${esc(m.version)}</span>` : ''}
        </div>
        ${m.description ? `<div style="font-size:12px;color:var(--text-secondary);line-height:1.5;margin-bottom:6px;">${esc(m.description)}</div>` : ''}
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          <span style="font-size:10px;padding:2px 8px;border-radius:4px;background:var(--bg-inset);border:1px solid var(--border);color:var(--text-muted);">Domain: ${esc(m.domain)}</span>
          ${m.source ? `<span style="font-size:10px;padding:2px 8px;border-radius:4px;background:var(--bg-inset);border:1px solid var(--border);color:var(--text-muted);">Source: ${esc(m.source)}</span>` : ''}
          <span style="font-size:10px;padding:2px 8px;border-radius:4px;background:var(--bg-inset);border:1px solid var(--border);color:var(--text-muted);">ID: ${esc(m.reference_model_id)}</span>
        </div>
      </div>
    </div>`;

    // IML source
    const imlId = 'refmodel-iml-' + i;
    html += `<div style="margin-bottom:16px;">
      <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px;">
        <span style="font-size:11px;font-weight:600;color:var(--text-dim);text-transform:uppercase;letter-spacing:0.05em;">Reference Model (IML)</span>
        <button class="copy-btn" onclick="event.stopPropagation();var t=document.getElementById('${imlId}');copyToClipboard(t.textContent,this)">Copy</button>
      </div>
      <pre id="${imlId}" style="display:none;">${esc(m.iml)}</pre>
      <div class="dp-code-block iml" style="max-height:300px;overflow-y:auto;">${highlightIMLSmart(m.iml)}</div>
    </div>`;

    // Symbols
    // Symbols omitted for reference models — the IML source is the authoritative listing

    // Verification goals
    if (m.verification_goals?.length) {
      html += `<div style="margin-bottom:16px;">
        <span style="font-size:11px;font-weight:600;color:var(--text-dim);text-transform:uppercase;letter-spacing:0.05em;display:block;margin-bottom:8px;">Reference Verification Goals (${m.verification_goals.length})</span>`;
      for (const vg of m.verification_goals) {
        const kindColors = { conformance: 'var(--accent)', invariant: 'var(--green)', refinement: 'var(--purple)' };
        html += `<div style="background:var(--bg-inset);border:1px solid var(--border);border-radius:6px;padding:10px 14px;margin-bottom:6px;">
          <div style="display:flex;align-items:center;gap:8px;margin-bottom:4px;">
            <span style="font-size:9px;font-weight:700;padding:2px 6px;border-radius:3px;text-transform:uppercase;background:var(--bg-deep);border:1px solid ${kindColors[vg.kind] || 'var(--border)'};color:${kindColors[vg.kind] || 'var(--text-muted)'};">${esc(vg.kind)}</span>
            <span style="font-size:12px;color:var(--text-primary);">${esc(vg.description)}</span>
          </div>
          <div class="dp-code-block iml" style="margin:4px 0 0 0;max-height:80px;font-size:11px;">${highlightIMLSmart(vg.iml)}</div>
        </div>`;
      }
      html += `</div>`;
    }

    // Linked policies
    if (linkedPolicies.length) {
      html += `<div>
        <span style="font-size:11px;font-weight:600;color:var(--text-dim);text-transform:uppercase;letter-spacing:0.05em;display:block;margin-bottom:8px;">Linked Policies</span>`;
      for (const p of linkedPolicies) {
        const ev = evalMap[p.policy_id];
        const st = ev?.status || 'unknown';
        const icon = st === 'passed' ? '\u2705' : st === 'failed' ? '\u274C' : st === 'not_applicable' ? '\u2796' : '\u2753';
        html += `<div style="display:flex;align-items:center;gap:8px;padding:6px 10px;background:var(--bg-inset);border:1px solid var(--border);border-radius:6px;margin-bottom:4px;">
          <span>${icon}</span>
          <span style="font-family:'SF Mono','Fira Code',monospace;font-size:11px;color:var(--text-primary);flex:1;">${esc(p.name)}</span>
          <span style="font-size:10px;color:var(--text-muted);">${esc(p.description || '')}</span>
        </div>`;
      }
      html += `</div>`;
    }

    html += `</div>`;
  }
  return html;
}

// ============================================================
// Artifact DAG View
// ============================================================
const DAG_TYPE_COLORS_DARK = {
  UserInstruction: { bg: '#1c1e26', border: '#6a7080', text: '#a0a4b0' },
  SourceCode: { bg: '#141822', border: '#4a78c0', text: '#90b0d8' },
  Documentation: { bg: '#141822', border: '#5888c0', text: '#90b0d8' },
  SearchResults: { bg: '#141822', border: '#5888c0', text: '#90b0d8' },
  AnalysisNote: { bg: '#181620', border: '#7858c0', text: '#b0a0d0' },
  Plan: { bg: '#181620', border: '#8870b8', text: '#b0a0d0' },
  Formalization: { bg: '#1a1428', border: '#6848b0', text: '#b0a0d0' },
  IMLModel: { bg: '#1a1428', border: '#8870b8', text: '#b0a0d0' },
  VerificationGoal: { bg: '#171634', border: '#6a54c8', text: '#a898e0' },
  VerificationResult: { bg: '#141e14', border: '#3a9860', text: '#80c8a0' },
  Decomposition: { bg: '#1e1c10', border: '#b89828', text: '#d8c870' },
  StateSpaceAnalysisResult: { bg: '#1e1c10', border: '#b89828', text: '#d8c870' },
  GeneratedTests: { bg: '#101c1e', border: '#2890a0', text: '#68b8c8' },
  CommandResult: { bg: '#1c1e26', border: '#6a7080', text: '#a0a4b0' },
  Diff: { bg: '#1a1e10', border: '#9db83a', text: '#c8d878' },
  Commit: { bg: '#1e1420', border: '#b85888', text: '#d898b8' },
  UserApproval: { bg: '#1e1c14', border: '#c09830', text: '#d8c870' },
  ReferenceModel: { bg: '#141820', border: '#5090c0', text: '#90b8d8' },
  Residual: { bg: '#241611', border: '#c06838', text: '#e0a070' },
};

const DAG_TYPE_COLORS_LIGHT = {
  UserInstruction: { bg: '#f0f1f4', border: '#8a8f9c', text: '#4a5060' },
  SourceCode: { bg: '#eaf0fa', border: '#3868b0', text: '#2050a0' },
  Documentation: { bg: '#eaf0fa', border: '#4878b0', text: '#2050a0' },
  SearchResults: { bg: '#eaf0fa', border: '#4878b0', text: '#2050a0' },
  AnalysisNote: { bg: '#f0ecfa', border: '#6848a8', text: '#4830a0' },
  Plan: { bg: '#f0ecfa', border: '#7860a0', text: '#4830a0' },
  Formalization: { bg: '#eee8fa', border: '#5838a0', text: '#4030a0' },
  IMLModel: { bg: '#eee8fa', border: '#7860a0', text: '#4030a0' },
  VerificationGoal: { bg: '#ece9fb', border: '#5a44b8', text: '#3d2aa0' },
  VerificationResult: { bg: '#e8f5ec', border: '#208848', text: '#186838' },
  Decomposition: { bg: '#f8f4e0', border: '#987810', text: '#685010' },
  StateSpaceAnalysisResult: { bg: '#f8f4e0', border: '#987810', text: '#685010' },
  GeneratedTests: { bg: '#e4f4f6', border: '#107888', text: '#106070' },
  CommandResult: { bg: '#f0f1f4', border: '#8a8f9c', text: '#4a5060' },
  Diff: { bg: '#f4f7e2', border: '#6f9e1e', text: '#527010' },
  Commit: { bg: '#faeef2', border: '#a83868', text: '#882050' },
  UserApproval: { bg: '#faf6e8', border: '#a08010', text: '#786010' },
  ReferenceModel: { bg: '#e8f0fa', border: '#3070a0', text: '#1a4878' },
  Residual: { bg: '#fdeee2', border: '#bf5a1e', text: '#984410' },
};

function isLightTheme() {
  return document.documentElement.getAttribute('data-theme') === 'light';
}

function dagTypeColor(type) {
  const palette = isLightTheme() ? DAG_TYPE_COLORS_LIGHT : DAG_TYPE_COLORS_DARK;
  return palette[type] || (isLightTheme()
    ? { bg: '#f0f1f4', border: '#b0b4bc', text: '#4a5060' }
    : { bg: '#1c1e26', border: '#3e4350', text: '#a0a4b0' });
}

// Display labels for artifact types: keep the underlying type key (data-model identity used for
// colors/matching) but present engine-neutral names in the UI (e.g. don't surface IML/ImandraX).
const DAG_TYPE_LABELS = {
  // IMLModel is canonical; FormalModel/Formalization are legacy synonyms — all shown as "Formal Model".
  IMLModel: 'Formal Model',
  FormalModel: 'Formal Model',
  Formalization: 'Formal Model',
  Residual: 'Residual',
};
function dagTypeLabel(type) { return DAG_TYPE_LABELS[type] || type; }

// A node's display label: a SourceCode/file artifact carries its full absolute path as `name`,
// which overflows the detail panel. Show just the basename; the full path stays available on hover.
function dagShortName(n) {
  return (typeof n === 'string' && n.includes('/')) ? (n.split('/').pop() || n) : n;
}

// Open/navigate to an artifact by id: in a host embedding (desktop) open the materialized file;
// standalone, jump to it in the DAG. Used by clickable input/output chips in the action detail.
function openArtifactRef(id) {
  if (!id) return;
  if (typeof window.__ponensOpenArtifact === 'function') { window.__ponensOpenArtifact(id); return; }
  try { switchView('dag'); } catch (e) { /* view may be pinned */ }
  try { selectDAGNode(id); } catch (e) { /* not a DAG node */ }
}

// Open the evidence behind a goal's acceptance item: an artifact (→ lineage node + detail), a policy
// (→ Policies view), or a residual (→ residual surface). Typed by the trace's own ids, not by prefix.
function openGoalEvidence(id) {
  if (!id) return;
  const sid = String(id);
  if ((traceData?.artifacts || []).some(a => a.artifact_id === sid)) { openArtifactRef(sid); return; }
  if ((traceData?.policies || []).some(p => p.policy_id === sid)
      || (traceData?.policy_evaluations || []).some(p => p.policy_id === sid)) {
    try { switchView('policy'); } catch (e) { /* view may be pinned */ }
    return;
  }
  if ((traceData?.residuals || []).some(r => r.residual_id === sid)) { openModal('residuals', sid); return; }
  openArtifactRef(sid); // fallback: best-effort DAG lookup
}

// --- Residuals as first-class artifacts (§13, v1.8) — JS mirror of lineage.py -------------------
// A residual is an artifact_type 'Residual' whose residual fields live in `payload` and which anchors
// into the DAG via `derived_from`. These helpers fold a legacy top-level `residuals[]` forward and
// project artifacts back to the flat residual shape the surface/attention/goal views consume.
// `summary` and `qualifier` are the readable half - a headline and its conditions, as opposed to
// `statement`, which is the full prose sentence a machine reader wants. Leaving them off this list meant
// a producer could write a scannable gap and the surface would still render the paragraph.
// A WHITELIST, applied in BOTH directions (residual -> artifact and back), so a key missing here is
// silently dropped from the record rather than merely unrendered. That is the hazard: the producer
// emits deliberately, nothing errors, and the field is gone by the time anything reads it.
//
// Found by running the readers over real producer output rather than diffing field names: five keys
// were being dropped across 52 residuals in the fixture corpus. Three of them - `property`,
// `assuming`, `checked_over` - were added to the producer and never added here, on the same day.
// `residual_id` is absent on purpose: it rides on the artifact wrapper as `artifact_id`.
const _RESIDUAL_KEYS = ['kind', 'severity', 'status', 'source', 'statement', 'summary', 'qualifier',
  'target', 'related_artifact_ids', 'suggested_check', 'introduced_by_action_id', 'tags', 'derived',
  // The witness for a refuted claim, and how a defeater attacks one - the two that carry
  // information no other field on the card does.
  'counterexample', 'defeater_kind',
  // Structured forms of what `qualifier` says in prose. Kept so a programmatic reader does not have
  // to parse the sentence back apart.
  'property', 'assuming', 'checked_over'];

function _isResidualArt(a) { return !!a && a.artifact_type === 'Residual'; }

/** A step's own words: `#22 Verify: all 7 amount invariants - PROVED`. */
function _actionLabel(id) {
  const a = (traceData?.actions || []).find(x => x.id === id);
  if (!a) return `#${id}`;
  const type = a.type || '';
  const label = a.label || '';
  // Some labels already lead with their type ("Verify: all 7 amount invariants"), others are a bare
  // path ("src/auth/machine.ts") that means nothing without it. Prefix only when it is not already there.
  const what = !label ? type
    : (type && !label.toLowerCase().startsWith(type.toLowerCase())) ? `${type}: ${label}`
    : label;
  return what ? `#${id} ${what}` : `#${id}`;
}

/** An artifact by the name its author gave it, falling back to the id. */
function _artifactLabel(id) {
  const a = traceData?._artifactMap?.[id];
  return a?.name ? `${a.name}` : String(id);
}

/** How a gap was closed, oldest first. A derived status with the decision left invisible would be the
 *  same opacity as editing the gap out, one level removed - the point of appending the resolution is
 *  that a reader sees who decided, on what grounds, and where in the work. `link` decides whether the
 *  deciding step is clickable (the modal can navigate; a static panel renders it plain). */
function _resolutionLines(r, link) {
  const hist = r.resolutions || (r.resolution ? [r.resolution] : []);
  return hist.map((res, i) => {
    const last = i === hist.length - 1;
    const who = res.by ? ' by ' + esc(res.by) : '';
    const when = res.at ? ' on ' + esc(String(res.at).slice(0, 10)) : '';
    const step = res.action_id != null
      ? ' at ' + (link ? _actionLink(res.action_id, '#' + res.action_id) : '#' + esc(String(res.action_id)))
      : '';
    const ev = (res.evidence_artifact_ids || []).filter(Boolean);
    const contested = (res.contested_by || []).filter(Boolean);
    return {
      last,
      contested,
      head: `${esc(res.status || '?')}${who}${when}${step}`
        + (contested.length
          ? ` <span class="mresidual-contested">contested by ${contested.map((id) => (link ? _artifactJump(id, id) : esc(id))).join(', ')}</span>`
          : ''),
      why: res.justification ? esc(res.justification) : '',
      evidence: ev.length
        ? 'evidence: ' + ev.map((id) => (link ? _artifactJump(id) : esc(_artifactLabel(id)))).join(', ')
        : '',
    };
  });
}

/** Link text that closes the modal, opens the Artifacts view, and selects that artifact. */
function _artifactJump(id, text) {
  const t = esc(text == null ? _artifactLabel(id) : text);
  return `<a href="#" onclick="event.preventDefault();event.stopPropagation();closeModal();switchView('dag');`
    + `selectDAGNode('${esc(id)}');" style="color:var(--accent);text-decoration:none;">${t}</a>`;
}

/** Link text that closes the modal, switches to the flow, and scrolls the step into view. */
/** Worst first. A CRITICAL gap listed below four LOW ones is a CRITICAL gap nobody reads. */
const _SEV_ORDER = { critical: 0, high: 1, medium: 2, low: 3, info: 4 };

/** The qualifier + the trail back, indented under the headline. */
// ============================================================
// ONE gap card. A gap was rendered three different ways - as a card in the Grade pane, as a row in
// the modal (severity on the RIGHT, `check:` not `try:`, its own card fill and a yellow glyph), and
// as a one-liner in a goal's attention list - with three provenance helpers and TWO severity
// palettes behind them (the modal made `high` amber and `low` grey; the Grade pane made `high` red
// and `low` blue). The same object should not change appearance depending on which door you opened.
// ============================================================

/** One severity ramp, used everywhere a gap is drawn. */
const GAP_SEV = { critical: '#e5534b', high: '#e0813a', medium: '#e0a458', low: '#6ea8fe', info: 'var(--text-secondary)' };
const GAP_SEV_RANK = { critical: 4, high: 3, medium: 2, low: 1, info: 0 };
const GAP_KIND = { assumption: 'assumption', unverified: 'unverified', out_of_scope: 'out of scope',
  limitation: 'limitation', open_question: 'open question' };
const GAP_STATUS = { open: '#e0a458', acknowledged: '#eab308', addressed: '#3fb950', waived: 'var(--text-muted)' };

/** "surfaced by #12 · about X · related: a, b" - the trail from a gap back to the work. */
function _gapProvenance(r) {
  const bits = [];
  // A gap states what the trace did NOT establish, so the first question is which step noticed.
  // Without it the card is an unattributed assertion inside a record whose whole claim is
  // attribution - so when no producer recorded one, say so rather than look complete.
  bits.push(r.introduced_by_action_id != null
    ? 'surfaced by ' + _actionLink(r.introduced_by_action_id, '#' + r.introduced_by_action_id)
    : '<span style="opacity:.7;">surfaced by: not recorded</span>');
  if (r.target?.target_id) {
    const t = r.target.target_type === 'artifact' ? _artifactJump(r.target.target_id)
      : r.target.target_type === 'action' && Number.isFinite(Number(r.target.target_id))
        ? _actionLink(Number(r.target.target_id))
        : esc((r.target.target_type || '') + ': ' + r.target.target_id);
    bits.push('about ' + t);
  }
  const rel = (r.related_artifact_ids || []).filter(Boolean);
  if (rel.length) {
    // A gap that touches every model in the run would otherwise list every model in the run.
    const shown = rel.slice(0, 3).map((id) => _artifactJump(id)).join(', ');
    bits.push('related: ' + (rel.length > 3 ? shown + ' +' + (rel.length - 3) + ' more' : shown));
  }
  return '<div class="gap-prov">' + bits.join(' &middot; ') + '</div>';
}

/** The card. Every surface that shows a gap in full uses this one. */
function _gapCard(r) {
  const sev = r.severity || 'info';
  const col = GAP_SEV[sev] || GAP_SEV.info;
  const status = r.status || 'open';
  // Each gap IS an artifact (§13), so the card opens it the way every other artifact reference does.
  const go = `closeModal();switchView('dag');selectDAGNode('${esc(r.residual_id)}');`;
  return `<div class="action-card gap-card" style="border-left:3px solid ${col};" role="button" tabindex="0"
      title="Open ${esc(r.residual_id)}" onclick="${go}"
      onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();${go}}">
    <div class="card-top" style="gap:8px;">
      <span class="gap-sev" style="color:${col};border-color:${col};">${esc(sev)}</span>
      <span class="gap-kind">${esc(GAP_KIND[r.kind] || r.kind || 'gap')}</span>
      ${status !== 'open' ? `<span class="gap-sev" style="color:${GAP_STATUS[status] || 'var(--text-muted)'};border-color:${GAP_STATUS[status] || 'var(--border)'};">${esc(status)}</span>` : ''}
      ${r.defeater_kind ? `<span class="gap-kind" title="How this attacks the claim">${esc(r.defeater_kind)}</span>` : ''}
      ${r.derived ? '<span class="gap-kind" style="opacity:.7;">derived</span>' : ''}
      <span class="gap-id">${esc(r.residual_id || '')} \u2192</span>
    </div>
    <div class="card-label" style="margin-top:2px;">${esc(r.summary || r.statement || '')}</div>
    ${r.qualifier && !(r.counterexample && /^counterexample:/i.test(r.qualifier))
      ? `<div class="card-rationale">${esc(r.qualifier)}</div>` : ''}
    ${r.counterexample ? `<pre class="gap-cex" title="The input that violates the claim">${esc(r.counterexample)}</pre>` : ''}
    ${r.suggested_check ? `<div class="card-rationale" style="font-style:italic;">try: ${esc(r.suggested_check)}</div>` : ''}
    ${_gapProvenance(r)}
    ${r.resolution_contested_by?.length ? `<div class="mresidual-reopened">open again &mdash; every closure is contested (${r.resolution_contested_by.map((id) => _artifactJump(id, id)).join(', ')})</div>` : ''}
    ${_resolutionLines(r, true).map((x) => `<div class="mresidual-res${x.last ? '' : ' superseded'}${x.contested.length ? ' contested' : ''}">`
      + `<span class="mresidual-res-h">${x.last ? '' : 'superseded &middot; '}${x.head}</span>`
      + (x.why ? `<div class="mresidual-res-w">${x.why}</div>` : '')
      + (x.evidence ? `<div class="mresidual-res-w">${x.evidence}</div>` : '')
      + `</div>`).join('')}
  </div>`;
}

/** Worst first. A CRITICAL listed under four LOWs is a CRITICAL nobody read. */
function _gapsBySeverity(rs) {
  return [...rs].sort((a, b) => (GAP_SEV_RANK[b.severity] || 0) - (GAP_SEV_RANK[a.severity] || 0));
}



function _actionLink(id, text) {
  const t = esc(text == null ? _actionLabel(id) : text);
  return `<a href="#" onclick="event.preventDefault();event.stopPropagation();closeModal();switchView('flow');`
    + `selectAction(${id});document.querySelector('.action-card[data-action-id=&quot;${id}&quot;]')`
    + `?.scrollIntoView({behavior:'smooth',block:'center'});" style="color:var(--accent);text-decoration:none;">${t}</a>`;
}

function _residualName(r) {
  const kind = (r.kind || 'residual').replace(/_/g, ' ');
  const stmt = (r.statement || '').trim();
  const short = stmt.length > 49 ? stmt.slice(0, 48) + '…' : stmt;
  return short ? `${kind}: ${short}` : kind;
}

function _residualAnchor(r) {
  const out = [];
  const t = r.target || {};
  if (t.target_type === 'artifact' && t.target_id) out.push(t.target_id);
  for (const id of (r.related_artifact_ids || [])) if (!out.includes(id)) out.push(id);
  return out;
}

function _residualToArtifact(r) {
  const payload = {};
  for (const k of _RESIDUAL_KEYS) if (r[k] != null) payload[k] = r[k];
  const a = { artifact_id: r.residual_id, artifact_type: 'Residual', name: _residualName(r), payload };
  const anc = _residualAnchor(r);
  if (anc.length) a.derived_from = anc;
  if (r.statement) a.summary = r.statement;
  if (r.introduced_by_action_id != null) a.producer_action_id = r.introduced_by_action_id;
  return a;
}

function _artifactToResidual(a) {
  const p = a.payload || {};
  const r = { residual_id: a.artifact_id };
  for (const k of _RESIDUAL_KEYS) if (p[k] != null) r[k] = p[k];
  if (r.statement == null && a.summary) r.statement = a.summary;
  // The artifact WRAPPER carries provenance too, and it is the half a producer is most likely to
  // fill: `producer_action_id` is required of every artifact, `payload.introduced_by_action_id` is
  // particular to residuals. Reading only the payload threw away the answer to "which step surfaced
  // this" on any trace that recorded it in the standard place.
  if (r.introduced_by_action_id == null && a.producer_action_id != null) {
    r.introduced_by_action_id = a.producer_action_id;
  }
  if (a.derived_from?.length) r.derived_from = a.derived_from;
  return r;
}

// A gap is closed by APPENDING a `ResidualResolution` artifact naming it (§13.3a, v1.14), never by
// editing the residual's `status`. The effective status is therefore derived here, exactly as
// `lineage.apply_resolutions` derives it in the CLI: declared status is the base, resolutions apply in
// ACTION order, last one wins. Keeping the two in step matters - a viewer that showed a gap as open
// while `ponens trace check` passed it (or the reverse) would be worse than showing neither.
const _isResolutionArt = (a) => !!a && a.artifact_type === 'ResidualResolution';

function _resolutionsOf(trace) {
  const rows = [];
  const when = _timeOf(trace) || ((aid) => aid);   // in time (§8.1 `seq`), as lineage.resolutions_of
  (trace.artifacts || []).forEach((a, i) => {
    if (!_isResolutionArt(a)) return;
    const p = a.payload || {};
    if (!p.residual_id) return;
    rows.push({
      order: Number.isFinite(a.producer_action_id) ? when(a.producer_action_id) : Infinity,
      i,
      residual_id: p.residual_id,
      row: {
        resolution_id: a.artifact_id, status: p.status, justification: p.justification,
        by: p.by, at: p.at, action_id: a.producer_action_id,
        evidence_artifact_ids: p.evidence_artifact_ids || [],
      },
    });
  });
  rows.sort((x, y) => (x.order - y.order) || (x.i - y.i));
  const out = {};
  for (const r of rows) (out[r.residual_id] = out[r.residual_id] || []).push(r.row);
  return out;
}

// A justification is a CLAIM, and a claim is attacked here with a Defeater (§13.2), never deleted. A
// `ResidualResolution` is an artifact, so a defeater can target it: while one stands, the closure is
// not in force and the gap is open again - with the waiver and the objection both still readable.
// Bounded iteration, and a tangle that does not settle reads AGAINST closure. Mirrors the CLI's
// `lineage.apply_resolutions` exactly; a viewer that disagreed with `ponens trace check` about what is
// open would be worse than one that showed neither.
const _CONTEST_ROUNDS = 8;

function _contestedIndex(residuals) {
  const out = {};
  for (const r of residuals) {
    if (String(r.kind || '').toLowerCase() !== 'defeater') continue;
    const refs = [];
    if (r.target?.target_type === 'artifact' && r.target.target_id) refs.push(r.target.target_id);
    for (const id of (r.related_artifact_ids || [])) if (id && !refs.includes(id)) refs.push(id);
    for (const ref of refs) (out[ref] = out[ref] || []).push(r.residual_id);
  }
  return out;
}

function _applyResolutions(residuals, trace) {
  const res = _resolutionsOf(trace);
  if (!Object.keys(res).length) return residuals;

  const byId = {};
  for (const r of residuals) byId[r.residual_id] = r;
  const contested = _contestedIndex(residuals);
  const status = {};
  for (const r of residuals) status[r.residual_id] = r.status || 'open';
  const liveDefeaters = (resId) => (contested[resId] || []).filter((d) => (status[d] || 'open') === 'open');

  let settled = false;
  for (let i = 0; i < _CONTEST_ROUNDS; i += 1) {
    let changed = false;
    for (const r of residuals) {
      let eff = r.status || 'open';
      for (const row of (res[r.residual_id] || [])) {
        if (liveDefeaters(row.resolution_id).length) continue;
        if (row.status) eff = row.status;
      }
      if (status[r.residual_id] !== eff) { status[r.residual_id] = eff; changed = true; }
    }
    if (!changed) { settled = true; break; }
  }

  for (const r of residuals) {
    const hist = res[r.residual_id];
    if (!hist || !hist.length) continue;
    r.declared_status = r.status || 'open';
    r.resolutions = hist;
    let inForce = null;
    for (const row of hist) {
      row.contested_by = settled ? liveDefeaters(row.resolution_id) : (contested[row.resolution_id] || []);
      if (!row.contested_by.length && row.status) inForce = row;
    }
    if (inForce) {
      r.status = inForce.status;
      r.resolution = inForce;
      if (inForce.justification && !r.justification) r.justification = inForce.justification;
    } else {
      r.status = r.declared_status;
      r.resolution_contested_by = [...new Set(hist.flatMap((x) => x.contested_by || []))].sort();
    }
  }
  return residuals;
}

function _residualSurface(trace) {
  const out = [], seen = new Set();
  for (const a of (trace.artifacts || [])) {
    if (!_isResidualArt(a)) continue;
    const r = _artifactToResidual(a);
    if (seen.has(r.residual_id)) continue;
    seen.add(r.residual_id); out.push(r);
  }
  for (const r of (trace.residuals || [])) {
    if (seen.has(r.residual_id)) continue;
    seen.add(r.residual_id); out.push(r);
  }
  return _applyResolutions(out, trace);
}

function _migrateResidualsInPlace(trace) {
  const legacy = trace.residuals || [];
  if (!legacy.length) return;
  trace.artifacts = trace.artifacts || [];
  const have = new Set(trace.artifacts.filter(_isResidualArt).map(a => a.artifact_id));
  for (const r of legacy) {
    if (have.has(r.residual_id)) continue;
    trace.artifacts.push(_residualToArtifact(r));
  }
  trace.residuals = [];
}

// Type-filter chips overlaid on the graph — the SAME per-type filter as the List view (toggles
// _dagListTypes), so clicking a type dims everything else in the DAG instead of opening a modal.
function _artifactCatsBar() {
  const arts = (traceData?.artifacts || []).slice();
  for (const rm of (traceData?.reference_models || [])) arts.push({ artifact_type: 'ReferenceModel' });
  const types = [];
  for (const a of arts) if (a.artifact_type && !types.includes(a.artifact_type)) types.push(a.artifact_type);
  if (!types.length) return '';
  const active = (t) => _dagListTypes === null || _dagListTypes.has(t);
  const chips = types.map((t) => {
    const c = dagTypeColor(t), n = arts.filter((a) => a.artifact_type === t).length, on = active(t);
    return `<button class="dag-fchip ${on ? 'on' : 'off'}" onclick="event.stopPropagation();toggleDagListType('${esc(t)}')"`
      + ` title="Show only ${esc(dagTypeLabel(t))} in the graph"`
      + ` style="${on ? `border-color:${c.border};color:${c.text};background:${c.bg};` : ''}">`
      + `${esc(dagTypeLabel(t))} <span class="dag-fchip-n">${n}</span></button>`;
  }).join('');
  return `<div class="dag-cats">${chips}</div>`;
}

function renderDAGView() {
  const el = document.getElementById('view-dag');
  const artifacts = traceData?.artifacts || [];
  const catBar = _artifactCatsBar();
  if (!artifacts.length) {
    el.innerHTML = catBar + `<div style="padding:48px 32px;max-width:640px;margin:0 auto;text-align:center;color:var(--text-dim);">
      <div style="font-size:32px;margin-bottom:12px;opacity:.5;">◇</div>
      <div style="font-size:15px;color:var(--text);margin-bottom:8px;">No lineage in this trace yet</div>
      <p style="font-size:13px;line-height:1.6;margin:0 0 16px;">
        This trace records <em>what the agent did</em>, but not the artifacts it produced or
        consumed &mdash; models, verification goals, generated tests, decompositions &mdash; so there is
        no data-flow graph to draw. The reasoning is in <strong>Flow</strong>; the gaps are in <strong>Residuals</strong>.
      </p>
      <p style="font-size:12px;line-height:1.6;margin:0;opacity:.8;">
        To see lineage here, have the agent emit artifacts and link them
        (<code>inputs</code>/<code>outputs</code>) so each result traces back to what produced it.
      </p>
    </div>`;
    return;
  }

  // List mode: a filterable table of artifacts instead of the graph (same data, different lens). The
  // per-type filters replace the category overlay, so catBar is omitted here.
  if (_dagViewMode === 'list') {
    el.innerHTML = `<div class="dag-topbar"><span class="dag-topspacer"></span><div class="dag-toprow">${_dagModeToggle()}</div></div>` + _dagListHtml();
    return;
  }

  // Top bar: filter chips take the left and wrap within their own space; the controls (Graph/List +
  // layout toggles) sit at the right in their own column, so the two can never overlap. Mounted before
  // the layout so it can measure how much of the pane the bar covers.
  const topbar = `<div class="dag-topbar">${catBar}<div class="dag-toprow">${_dagModeToggle()}${_dagGraphToolbar()}</div></div>`;
  el.innerHTML = topbar;
  const pane = el.getBoundingClientRect();
  const fitH = _dagFitArea(pane).h;

  // Inject reference models as pseudo-artifacts
  const refModels = traceData?.reference_models || [];
  const allArtifacts = [...artifacts];
  for (const rm of refModels) {
    allArtifacts.push({
      artifact_id: rm.reference_model_id,
      artifact_type: 'ReferenceModel',
      name: rm.name,
      format: 'iml',
      revision: null,
      derived_from: [],
      summary: rm.description,
      _isRefModel: true,
    });
  }
  // Residuals are first-class artifacts (type "Residual") in traceData.artifacts, so they already
  // appear in allArtifacts — declared negative space hung off (derived_from) the artifact it annotates.

  // Find policies that reference a model and link to conformance VG artifacts
  const policies = traceData?.policies || [];
  for (const p of policies) {
    if (p.reference_model_id) {
      // Find VG artifacts produced by actions that reference this model
      for (const a of (traceData?.actions || [])) {
        if (a.request?.reference_model_id === p.reference_model_id) {
          for (const outId of (a._original_outputs || a.outputs || [])) {
            const art = allArtifacts.find(x => x.artifact_id === outId || x.name === outId);
            if (art && !art.derived_from?.includes(p.reference_model_id)) {
              art.derived_from = art.derived_from || [];
              if (!art.derived_from.includes(p.reference_model_id)) {
                art.derived_from.push(p.reference_model_id);
              }
            }
          }
        }
      }
    }
  }

  // Build dependency graph
  const artMap = {};
  for (const a of allArtifacts) artMap[a.artifact_id] = a;

  // When "group residuals" is on, residual nodes are laid out as a separate cluster (below), so the
  // positive-space graph packs without them interspersed on the leaf row.
  const positioned = _dagGroupResiduals ? allArtifacts.filter(a => !_isResidualArt(a)) : allArtifacts;

  // Topological sort for Y positioning
  const levels = {};
  function getLevel(id, visited) {
    if (levels[id] != null) return levels[id];
    if (!visited) visited = new Set();
    if (visited.has(id)) return 0;
    visited.add(id);
    const art = artMap[id];
    if (!art) return 0;
    const parents = art.derived_from || [];
    if (!parents.length) { levels[id] = 0; return 0; }
    let maxParent = 0;
    for (const pid of parents) {
      maxParent = Math.max(maxParent, getLevel(pid, visited));
    }
    levels[id] = maxParent + 1;
    return levels[id];
  }
  for (const a of positioned) getLevel(a.artifact_id);

  // Pin RESULT leaves to the bottom row: a node with no downstream (nothing derives from it) that is
  // itself derived from something is a resulting artifact — line them all up on one row instead of
  // scattering by dependency depth, so the graph reads "inputs on top, results on the bottom".
  const maxNatural = Math.max(0, ...positioned.map(a => levels[a.artifact_id] || 0));
  const hasChild = new Set();
  for (const a of allArtifacts) for (const pid of (a.derived_from || [])) hasChild.add(pid);
  for (const a of positioned) {
    const id = a.artifact_id;
    if (!hasChild.has(id) && (a.derived_from || []).length > 0) levels[id] = maxNatural;
  }

  // Group by level
  const byLevel = {};
  for (const a of positioned) {
    const lv = levels[a.artifact_id] || 0;
    if (!byLevel[lv]) byLevel[lv] = [];
    byLevel[lv].push(a);
  }

  const maxLevel = Math.max(...Object.keys(byLevel).map(Number), 0);
  const nodeW = 150, nodeH = 70, gapX = 30, gapY = 80, padX = 60, padY = 60, rowGapY = 24;

  // Wrap each level onto rows of at most `cols` nodes, with the `cols` that lets fit-to-view draw the
  // graph LARGEST in this pane. One row per level made a 150-artifact trace a ~9000px-wide sliver that
  // a side pane shrank to unreadable dots. A pane with no size yet (hidden) is assumed 4:3.
  const counts = [];
  for (let lv = 0; lv <= maxLevel; lv++) counts.push((byLevel[lv] || []).length);
  const graphSize = (c) => ({
    w: Math.max(800, c * (nodeW + gapX) + padX * 2),
    h: padY * 2 + maxLevel * gapY
      + counts.reduce((s, n) => { const r = Math.max(1, Math.ceil(n / c)); return s + r * nodeH + (r - 1) * rowGapY; }, 0),
  });
  const paneW = pane.width || 4, paneH = fitH || 3;
  let cols = 1, best = 0;
  for (let c = 1; c <= Math.max(1, ...counts); c++) {
    const { w, h } = graphSize(c), s = Math.min(paneW / w, paneH / h);
    if (s > best) { best = s; cols = c; }
  }

  // Compute positions
  const positions = {};
  let { w: graphW, h: graphH } = graphSize(cols);
  let rowTop = padY;
  for (let lv = 0; lv <= maxLevel; lv++) {
    const arts = byLevel[lv] || [];
    arts.forEach((a, i) => {
      const r = Math.floor(i / cols), k = i % cols, inRow = Math.min(cols, arts.length - r * cols);
      const startX = (graphW - (inRow * nodeW + (inRow - 1) * gapX)) / 2;
      positions[a.artifact_id] = {
        x: startX + k * (nodeW + gapX) + nodeW / 2,
        y: rowTop + r * (nodeH + rowGapY) + nodeH / 2
      };
    });
    const r = Math.max(1, Math.ceil(arts.length / cols));
    rowTop += r * nodeH + (r - 1) * rowGapY + gapY;
  }

  // "Group residuals": collapse every Residual node into a single group container to the right of the
  // graph — a distinct rectangle you double-click to expand (members laid out inside) or collapse.
  let residualGroup = null;
  const residualMembers = _dagGroupResiduals ? allArtifacts.filter(a => _isResidualArt(a)) : [];
  if (residualMembers.length) {
    const colX = graphW + gapX + nodeW / 2 + 24;
    if (_dagResidualGroupExpanded) {
      const headerH = 30, padIn = 14, stepY = nodeH + 14;
      const firstCY = padY + headerH + padIn + nodeH / 2;
      residualMembers.forEach((a, i) => { positions[a.artifact_id] = { x: colX, y: firstCY + i * stepY }; });
      const boxH = headerH + padIn * 2 + residualMembers.length * nodeH + (residualMembers.length - 1) * 14;
      residualGroup = { expanded: true, left: colX - nodeW / 2 - padIn, top: padY,
        w: nodeW + padIn * 2, h: boxH, n: residualMembers.length };
      graphW = residualGroup.left + residualGroup.w + padX;
    } else {
      const cy = Math.max(padY + nodeH / 2, graphH / 2);
      positions[RESIDUAL_GROUP_ID] = { x: colX, y: cy };
      residualGroup = { expanded: false, x: colX, y: cy, n: residualMembers.length };
      graphW = colX + nodeW / 2 + padX;
    }
  }

  // User drag overrides win over the computed layout, and persist across re-renders until Reset.
  for (const id in _dagNodeOverrides) if (positions[id]) positions[id] = { ..._dagNodeOverrides[id] };

  // Grow the canvas so any node moved/placed beyond the computed bounds stays reachable.
  for (const id in positions) {
    graphW = Math.max(graphW, positions[id].x + nodeW / 2 + padX);
    graphH = Math.max(graphH, positions[id].y + nodeH / 2 + padY);
  }

  // Type filter (shared with the List view): artifacts whose type is toggled OFF are dimmed in place.
  const _dimIds = new Set();
  if (_dagListTypes) for (const a of allArtifacts) if (!_dagListTypes.has(a.artifact_type)) _dimIds.add(a.artifact_id);

  // Render wrapper with pan/zoom
  let html = `<div class="dag-canvas-wrap" id="dagWrap">`;
  html += `<div class="dag-inner" id="dagInner" style="width:${graphW}px;height:${graphH}px;">`;

  // Precompute edges with their fixed styling, so a live node-drag can cheaply redraw just geometry
  // (via _dagEdgesInner) without re-running the whole layout.
  const light = isLightTheme();
  const edgeColor = light ? '#b0b4bc' : '#3e4350';
  const edges = [];
  const seenGroupEdge = new Set();
  for (const a of allArtifacts) {
    if (!positions[a.artifact_id]) {
      // A collapsed residual member: redirect its anchor edges to the group box (aggregated + deduped).
      if (_isResidualArt(a) && residualGroup && !residualGroup.expanded) {
        for (const pid of (a.derived_from || [])) {
          if (!positions[pid] || seenGroupEdge.has(pid)) continue;
          seenGroupEdge.add(pid);
          edges.push({ pid, cid: RESIDUAL_GROUP_ID, color: edgeColor, dash: '', dim: '' });
        }
      }
      continue;
    }
    for (const pid of (a.derived_from || [])) {
      if (!positions[pid]) continue;
      const isSup = a.supersedes === pid;
      edges.push({
        pid, cid: a.artifact_id,
        color: isSup ? (light ? '#a08010' : '#c09830') : edgeColor,
        dash: isSup ? 'stroke-dasharray="6,3"' : '',
        dim: (_dimIds.has(pid) || _dimIds.has(a.artifact_id)) ? ' dag-type-dim' : '',
      });
    }
  }
  _dagEdges = edges; _dagPositions = positions; _dagNodeW = nodeW; _dagNodeH = nodeH;

  // SVG for edges. overflow:visible so a node dragged BEYOND the initial graph bounds keeps its curves
  // (a non-root <svg> clips to its width/height box by default, which would make those edges vanish).
  html += `<svg id="dagEdges" width="${graphW}" height="${graphH}" style="position:absolute;inset:0;overflow:visible;pointer-events:none;">${_dagEdgesInner()}</svg>`;

  // Residual group container — rendered BEFORE the nodes so an expanded box sits behind its members.
  if (residualGroup) {
    const gcol = dagTypeColor('Residual');
    if (residualGroup.expanded) {
      html += `<div class="dag-group expanded" data-artifact-id="${RESIDUAL_GROUP_ID}" style="left:${residualGroup.left}px;top:${residualGroup.top}px;width:${residualGroup.w}px;height:${residualGroup.h}px;border-color:${gcol.border};background:${gcol.bg}55;"
        ondblclick="event.stopPropagation();toggleResidualGroupExpanded()" title="Double-click to collapse">
        <div class="dag-group-header" style="color:${gcol.text};">▾ Residuals (${residualGroup.n})</div>
      </div>`;
    } else {
      const g = positions[RESIDUAL_GROUP_ID];
      html += `<div class="dag-group collapsed" data-artifact-id="${RESIDUAL_GROUP_ID}" style="left:${g.x - nodeW/2}px;top:${g.y - nodeH/2}px;width:${nodeW}px;height:${nodeH}px;background:${gcol.bg};border-color:${gcol.border};"
        ondblclick="event.stopPropagation();toggleResidualGroupExpanded()" title="Double-click to expand">
        <span class="dn-type" style="background:${gcol.border}33;color:${gcol.text};">Residual group</span>
        <span class="dn-name">▸ Residuals (${residualGroup.n})</span>
      </div>`;
    }
  }

  // Nodes
  for (const a of allArtifacts) {
    const pos = positions[a.artifact_id];
    if (!pos) continue;
    const col = dagTypeColor(a.artifact_type);
    const isSuperseded = allArtifacts.some(other => other.supersedes === a.artifact_id);
    const supClass = isSuperseded ? ' superseded' : '';
    const refStyle = a._isRefModel ? 'border-style:dashed;border-width:2px;' : '';

    const typeDim = _dimIds.has(a.artifact_id) ? ' dag-type-dim' : '';
    html += `<div class="dag-node${supClass}${typeDim}" data-artifact-id="${esc(a.artifact_id)}"
      style="left:${pos.x - nodeW/2}px;top:${pos.y - nodeH/2}px;width:${nodeW}px;height:${nodeH}px;
      background:${col.bg};border-color:${col.border};${refStyle}"
      onclick="event.stopPropagation();dagNodeClick('${esc(a.artifact_id)}')">
      <span class="dn-type" style="background:${col.border}33;color:${col.text};">${esc(dagTypeLabel(a.artifact_type))}</span>
      <span class="dn-name" title="${esc(a.name || a.artifact_id)}">${esc(a.name || a.artifact_id)}</span>
      ${a.revision ? `<span class="dn-rev">rev ${a.revision}</span>` : ''}
    </div>`;
  }

  html += `</div>`; // dag-inner

  // Detail panel
  html += `<div class="dag-detail" id="dagDetail" style="display:none;"></div>`;

  // Controls
  html += `<div class="dag-controls">
    <button id="dagShowAll" onclick="event.stopPropagation();clearDagIsolation()" title="Show all nodes (clear isolation)" style="display:none;width:auto;padding:0 10px;">Show all</button>
    <button onclick="dagZoom(1.2)" title="Zoom in">+</button>
    <button onclick="dagZoom(0.8)" title="Zoom out">\u2212</button>
    <button onclick="dagFit()" title="Fit to view">\u2922</button>
  </div>`;

  // Legend: only the edge style. The type chips in the top bar already key every node colour (with
  // counts); repeating them here, in a narrow pane, stacked into a column of type boxes over the
  // middle of the graph that read as the graph itself.
  html += `<div class="dag-legend">`;
  const supColor = isLightTheme() ? '#a08010' : '#c09830';
  const supBg = isLightTheme() ? '#faf6e8' : '#1e1c14';
  html += `<span style="font-size:10px;padding:2px 8px;border-radius:4px;background:${supBg};border:1px dashed ${supColor};color:${supColor};">--- supersedes</span>`;
  html += `</div>`;

  html += `</div>`; // dag-canvas-wrap
  el.innerHTML = topbar + html;

  // Initialize pan/zoom. If the user has an active zoom/pan (set via a gesture), RESTORE it so a live
  // re-render — the trace refreshes continuously while the agent works — doesn't snap the canvas back to
  // fit. Only auto-fit when there's no remembered view (a fresh trace, or an explicit reset cleared it).
  _dagState = { scale: 1, panX: 0, panY: 0, dragging: false, startX: 0, startY: 0, graphW, graphH };
  if (_dagUserView) {
    _dagState.scale = _dagUserView.scale;
    _dagState.panX = _dagUserView.panX;
    _dagState.panY = _dagUserView.panY;
    dagApplyTransform();
  } else {
    dagFit();
  }
  initDAGPanZoom();
  initDAGNodeDrag();
}

let _dagState = null;
// The user's remembered zoom/pan (see dagRememberView). null → the next DAG render fits to screen.
let _dagUserView = null;
// Node-layout state: user drag overrides (id → {x,y}), the "group residuals" toggle, and the live
// edge/position tables a drag needs to redraw edges without re-running the layout.
const RESIDUAL_GROUP_ID = '__residual_group__';
let _dagNodeOverrides = {};
let _dagGroupResiduals = false;
let _dagResidualGroupExpanded = false;   // when grouped: is the group container open?
let _dagSuppressClick = false;
let _dagEdges = [];
let _dagPositions = {};
let _dagNodeW = 150;
let _dagNodeH = 70;

// The geometry of one edge (curve + arrowhead), DIRECTION-AWARE so it stays correct after a node is
// dragged anywhere: the curve exits the side of the parent that faces the child and enters the side of
// the child that faces the parent (top↔bottom), and the arrowhead points inward. Both the initial
// render and the live drag-redraw use this one helper so they can never disagree.
function _dagEdgeGeom(from, to, nodeH) {
  const down = to.y >= from.y;                            // child below the parent?
  const fy = from.y + (down ? nodeH / 2 : -nodeH / 2);   // exit point on the parent
  const ty = to.y + (down ? -nodeH / 2 : nodeH / 2);     // entry point on the child
  const midY = (fy + ty) / 2;
  const d = `M${from.x},${fy} C${from.x},${midY} ${to.x},${midY} ${to.x},${ty}`;
  const points = down
    ? `${to.x},${ty} ${to.x - 5},${ty - 9} ${to.x + 5},${ty - 9}`   // arrow into the top edge
    : `${to.x},${ty} ${to.x - 5},${ty + 9} ${to.x + 5},${ty + 9}`;  // arrow into the bottom edge
  return { d, points };
}

// Build the edge SVG markup from current positions — used for the INITIAL render (parsed as part of
// the parent div's HTML, so the children land in the SVG namespace correctly).
function _dagEdgesInner() {
  const nodeH = _dagNodeH;
  let s = '';
  for (const e of _dagEdges) {
    const from = _dagPositions[e.pid], to = _dagPositions[e.cid];
    if (!from || !to) continue;
    const g = _dagEdgeGeom(from, to, nodeH);
    s += `<path class="dag-edge${e.dim}" data-from="${esc(e.pid)}" data-to="${esc(e.cid)}" d="${g.d}" fill="none" stroke="${e.color}" stroke-width="2" ${e.dash} opacity="0.7"/>`;
    s += `<polygon class="dag-edge${e.dim}" data-from="${esc(e.pid)}" data-to="${esc(e.cid)}" points="${g.points}" fill="${e.color}" opacity="0.7"/>`;
  }
  return s;
}

// Live edge update during a drag: mutate the EXISTING path/polygon geometry attributes in place.
// (Reassigning an <svg>'s innerHTML doesn't re-render new SVG-namespaced children in WebKit, so a
// drag would leave the curves behind — updating attributes on the live elements always works.)
function _dagRedrawEdges() {
  const svg = document.getElementById('dagEdges');
  if (!svg) return;
  const nodeH = _dagNodeH;
  svg.querySelectorAll('.dag-edge').forEach(el => {
    const from = _dagPositions[el.getAttribute('data-from')];
    const to = _dagPositions[el.getAttribute('data-to')];
    if (!from || !to) return;
    const g = _dagEdgeGeom(from, to, nodeH);
    if (el.tagName.toLowerCase() === 'path') el.setAttribute('d', g.d);
    else el.setAttribute('points', g.points);
  });
}

// Top-right layout controls: Reset (only when there are drag overrides) + a Group-residuals checkbox
// (only when the trace has residual nodes to group).
function _dagGraphToolbar() {
  const hasOverrides = Object.keys(_dagNodeOverrides).length > 0;
  const hasResiduals = (traceData?.artifacts || []).some(_isResidualArt);
  let h = `<div class="dag-gtools">`;
  h += `<button id="dagResetLayout" class="dag-gbtn" onclick="event.stopPropagation();dagResetLayout()" title="Restore the automatic layout" ${hasOverrides ? '' : 'style="display:none;"'}>↺ Reset layout</button>`;
  if (hasResiduals) {
    h += `<label class="dag-gcheck" title="Collapse residuals into one group box (double-click it to expand)"><input type="checkbox" ${_dagGroupResiduals ? 'checked' : ''} onchange="event.stopPropagation();toggleGroupResiduals(this.checked)">Group residuals</label>`;
  }
  h += `</div>`;
  return h;
}

// A node's own click, guarded so the mouseup that ENDS a drag doesn't also select the node.
function dagNodeClick(id) {
  if (_dagSuppressClick) return;
  selectDAGNode(id);
}

function dagResetLayout() {
  _dagNodeOverrides = {};
  _dagUserView = null;   // Reset layout also restores the fitted zoom/pan
  renderDAGView();
}

function toggleGroupResiduals(on) {
  _dagGroupResiduals = !!on;
  _dagResidualGroupExpanded = false;   // grouped view starts collapsed
  _dagNodeOverrides = {};               // a fresh grouping supersedes prior manual drags
  renderDAGView();
}

function toggleResidualGroupExpanded() {
  _dagResidualGroupExpanded = !_dagResidualGroupExpanded;
  renderDAGView();
}

function _updateDagResetVisibility() {
  const b = document.getElementById('dagResetLayout');
  if (b) b.style.display = Object.keys(_dagNodeOverrides).length ? '' : 'none';
}

// Make each node draggable. A drag repositions the node live (with edges following) and records an
// override; a plain press with no movement falls through to dagNodeClick (selection).
function initDAGNodeDrag() {
  document.querySelectorAll('#dagInner .dag-node').forEach((node) => {
    node.addEventListener('mousedown', (e) => {
      if (e.button !== 0) return;
      e.stopPropagation();  // don't let the canvas start a pan
      const id = node.getAttribute('data-artifact-id');
      const orig = { ...(_dagPositions[id] || { x: 0, y: 0 }) };
      const sx = e.clientX, sy = e.clientY;
      let moved = false;
      const onMove = (ev) => {
        if (!moved && (Math.abs(ev.clientX - sx) > 3 || Math.abs(ev.clientY - sy) > 3)) {
          moved = true; node.classList.add('dragging');
        }
        if (!moved) return;
        const scale = _dagState?.scale || 1;
        _dagPositions[id] = { x: orig.x + (ev.clientX - sx) / scale, y: orig.y + (ev.clientY - sy) / scale };
        node.style.left = (_dagPositions[id].x - _dagNodeW / 2) + 'px';
        node.style.top = (_dagPositions[id].y - _dagNodeH / 2) + 'px';
        _dagRedrawEdges();
      };
      const onUp = () => {
        window.removeEventListener('mousemove', onMove);
        window.removeEventListener('mouseup', onUp);
        node.classList.remove('dragging');
        if (moved) {
          _dagNodeOverrides[id] = { ..._dagPositions[id] };
          _dagSuppressClick = true;                       // swallow the click that follows this mouseup
          setTimeout(() => { _dagSuppressClick = false; }, 0);
          _updateDagResetVisibility();
        }
      };
      window.addEventListener('mousemove', onMove);
      window.addEventListener('mouseup', onUp);
    });
  });
}

function dagApplyTransform() {
  const inner = document.getElementById('dagInner');
  if (!inner || !_dagState) return;
  inner.style.transform = `translate(${_dagState.panX}px, ${_dagState.panY}px) scale(${_dagState.scale})`;
}

// Remember the current view as a DELIBERATE user choice (called from the pan/zoom gestures, never from the
// automatic dagFit) so it survives the next re-render — a trace refresh while the agent works must not yank
// the canvas back to fit.
function dagRememberView() {
  if (_dagState) _dagUserView = { scale: _dagState.scale, panX: _dagState.panX, panY: _dagState.panY };
}

function dagZoom(factor) {
  if (!_dagState) return;
  const wrap = document.getElementById('dagWrap');
  if (!wrap) return;
  const rect = wrap.getBoundingClientRect();
  const cx = rect.width / 2, cy = rect.height / 2;
  // Zoom around center of viewport
  const newScale = Math.max(0.15, Math.min(3, _dagState.scale * factor));
  const ratio = newScale / _dagState.scale;
  _dagState.panX = cx - ratio * (cx - _dagState.panX);
  _dagState.panY = cy - ratio * (cy - _dagState.panY);
  _dagState.scale = newScale;
  dagApplyTransform();
  dagRememberView();
}

function dagFit() {
  if (!_dagState) return;
  const wrap = document.getElementById('dagWrap');
  if (!wrap) return;
  const rect = wrap.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  const { top, h } = _dagFitArea(rect);
  const scaleX = rect.width / _dagState.graphW;
  const scaleY = h / _dagState.graphH;
  _dagState.scale = Math.min(scaleX, scaleY) * 0.9;
  _dagState.panX = (rect.width - _dagState.graphW * _dagState.scale) / 2;
  _dagState.panY = top + (h - _dagState.graphH * _dagState.scale) / 2;
  dagApplyTransform();
}

// The part of the canvas a fit fills: below the overlaid chip bar (a third of a narrow pane) and above
// the zoom controls — never less than half the pane, however tall the bar wraps.
function _dagFitArea(rect) {
  const bar = document.querySelector('#view-dag .dag-topbar');
  const top = bar ? bar.offsetTop + bar.offsetHeight : 0;
  return { top, h: Math.max(rect.height - top - 56, rect.height / 2) };
}

// Refit when the pane changes size (a side pane dragged wider, or shown after rendering hidden) — the
// fit was only ever taken once, at render. A view the user zoomed or panned is theirs and stays put.
if (window.ResizeObserver && document.getElementById('view-dag')) {
  new ResizeObserver(() => { if (_dagViewMode === 'graph' && !_dagUserView) dagFit(); })
    .observe(document.getElementById('view-dag'));
}

function initDAGPanZoom() {
  const wrap = document.getElementById('dagWrap');
  if (!wrap) return;

  wrap.addEventListener('mousedown', (e) => {
    if (e.target.closest('.dag-node') || e.target.closest('.dag-group') || e.target.closest('.dag-detail') || e.target.closest('.dag-controls')) return;
    _dagState.dragging = true;
    _dagState.moved = false; // becomes true on a real pan — distinguishes a click from a drag
    _dagState.startX = e.clientX - _dagState.panX;
    _dagState.startY = e.clientY - _dagState.panY;
    wrap.classList.add('dragging');
    e.preventDefault();
  });

  window.addEventListener('mousemove', (e) => {
    if (!_dagState?.dragging) return;
    if (Math.abs(e.clientX - (_dagState.startX + _dagState.panX)) > 3 || Math.abs(e.clientY - (_dagState.startY + _dagState.panY)) > 3) _dagState.moved = true;
    _dagState.panX = e.clientX - _dagState.startX;
    _dagState.panY = e.clientY - _dagState.startY;
    dagApplyTransform();
    dagRememberView();
  });

  window.addEventListener('mouseup', () => {
    if (!_dagState) return;
    const wasClick = _dagState.dragging && !_dagState.moved;
    _dagState.dragging = false;
    wrap.classList.remove('dragging');
    // A plain click on the empty canvas (no drag) clears the isolation + selection.
    if (wasClick) clearDagIsolation();
  });

  wrap.addEventListener('wheel', (e) => {
    e.preventDefault();
    const factor = e.deltaY < 0 ? 1.1 : 0.9;
    const rect = wrap.getBoundingClientRect();
    const mx = e.clientX - rect.left, my = e.clientY - rect.top;
    const newScale = Math.max(0.15, Math.min(3, _dagState.scale * factor));
    const ratio = newScale / _dagState.scale;
    _dagState.panX = mx - ratio * (mx - _dagState.panX);
    _dagState.panY = my - ratio * (my - _dagState.panY);
    _dagState.scale = newScale;
    dagApplyTransform();
    dagRememberView();
  }, { passive: false });
}

let _selectedDAGNode = null;

// Artifacts view has two lenses: the lineage GRAPH (default) and a filterable LIST. --------------------
let _dagViewMode = 'graph';           // 'graph' | 'list'
let _dagListTypes = null;             // null = all types shown; else a Set of active artifact_types
let _dagListSortDesc = true;          // artifact list order: newest (highest action #) first by default

function _dagModeToggle() {
  const b = (m, label) => `<button class="dag-mode-btn ${_dagViewMode === m ? 'active' : ''}" `
    + `onclick="event.stopPropagation();setDagMode('${m}')">${label}</button>`;
  return `<div class="dag-mode">${b('graph', 'Graph')}${b('list', 'List')}</div>`;
}

function setDagMode(m) { _dagViewMode = m; renderDAGView(); }

function toggleDagListType(t) {
  const all = [...new Set((traceData?.artifacts || []).map((a) => a.artifact_type))];
  if (_dagListTypes === null) _dagListTypes = new Set(all);
  if (_dagListTypes.has(t)) _dagListTypes.delete(t); else _dagListTypes.add(t);
  if (_dagListTypes.size === all.length) _dagListTypes = null;   // everything on → back to "all"
  renderDAGView();
}

// Flip the artifact list between newest-first and oldest-first (by producer action #).
function toggleDagListSort() { _dagListSortDesc = !_dagListSortDesc; renderDAGView(); }

// Open an artifact from a list row. In a host embedding (desktop), open the host's individual-artifact
// view (rich result view for results, else the file) — mirroring the DAG node detail's actions. In the
// standalone viewer (no host), drop into the graph isolated on that node.
function dagListOpen(id) {
  const isResidual = (traceData?.residuals || []).some(r => r.residual_id === id);
  if (!isResidual) {   // residuals aren't host files/results — show them in the graph detail instead
    const art = traceData?._artifactMap?.[id];
    const RICH = ['StateSpaceAnalysisResult', 'VerificationResult', 'VerificationGoal', 'ConformanceResult', 'Decomp', 'Decomposition'];
    if (art && RICH.includes(art.artifact_type) && /^fr\d+/.test(String(id)) && typeof window.__ponensOpenResult === 'function') {
      window.__ponensOpenResult(id); return;
    }
    if (typeof window.__ponensOpenArtifact === 'function') { window.__ponensOpenArtifact(id); return; }
  }
  _dagViewMode = 'graph'; renderDAGView(); selectDAGNode(id);
}

function _dagListHtml() {
  const arts = (traceData?.artifacts || []).slice();
  for (const rm of (traceData?.reference_models || [])) {
    arts.push({ artifact_id: rm.reference_model_id, artifact_type: 'ReferenceModel', name: rm.name });
  }
  // Residual artifacts are already in traceData.artifacts (§13 v1.8) — no synthesis needed.
  // ordered, de-duped types (for the filter row), with counts
  const types = [];
  for (const a of arts) if (!types.includes(a.artifact_type)) types.push(a.artifact_type);
  const active = (t) => _dagListTypes === null || _dagListTypes.has(t);
  const chips = types.map((t) => {
    const c = dagTypeColor(t);
    const n = arts.filter((a) => a.artifact_type === t).length;
    const on = active(t);
    return `<button class="dag-fchip ${on ? 'on' : 'off'}" onclick="event.stopPropagation();toggleDagListType('${esc(t)}')"`
      + ` title="Click to ${on ? 'hide' : 'show'} ${esc(dagTypeLabel(t))} artifacts"`
      + ` style="${on ? `border-color:${c.border};color:${c.text};background:${c.bg};` : ''}">`
      + `${esc(dagTypeLabel(t))} <span class="dag-fchip-n">${n}</span></button>`;
  }).join('');
  const filterLabel = `<span class="dag-flabel">Filter by type <span class="dag-flabel-hint">— click to toggle</span></span>`;

  // Order by when the producer action happened (§8.1 `seq`, else its #); newest first by default, flippable via the header.
  const when = _timeOf(traceData) || ((aid) => aid);
  const ord = (a) => (a.producer_action_id != null ? Number(when(a.producer_action_id)) : -1);
  const shownArts = arts.filter((a) => active(a.artifact_type))
    .sort((a, b) => (_dagListSortDesc ? 1 : -1) * (ord(b) - ord(a)));
  const rows = shownArts.map((a) => {
    const c = dagTypeColor(a.artifact_type);
    const parents = (a.derived_from || []).map((p) => esc(dagShortName(traceData._artifactMap?.[p]?.name || p))).join(', ');
    const meta = [];
    if (parents) meta.push(`← ${parents}`);
    if (a.format) meta.push(esc(a.format));
    // Show the id only when it differs from the (short) name — otherwise it's just repeated.
    const nm = dagShortName(a.name || a.artifact_id);
    const showId = a.artifact_id && a.artifact_id !== (a.name || a.artifact_id);
    const num = a.producer_action_id != null ? `#${esc(String(a.producer_action_id))}` : '';
    return `<tr class="dag-lrow" onclick="dagListOpen('${esc(a.artifact_id)}')" title="Show in graph">`
      + `<td class="dag-lnum">${num}</td>`
      + `<td><span class="dag-ltype" style="background:${c.bg};color:${c.text};border-color:${c.border};">${esc(dagTypeLabel(a.artifact_type))}</span></td>`
      + `<td class="dag-lname">${esc(nm)}${showId ? `<span class="dag-lid">${esc(a.artifact_id)}</span>` : ''}</td>`
      + `<td class="dag-lmeta">${meta.join(' · ')}</td></tr>`;
  }).join('');

  const shownN = shownArts.length;
  const caret = _dagListSortDesc ? '▼' : '▲';
  const thead = `<thead><tr class="dag-lhead">`
    + `<th class="dag-lnum dag-lsort" onclick="toggleDagListSort()" title="Creation order — click to sort ${_dagListSortDesc ? 'oldest' : 'newest'} first"># ${caret}</th>`
    + `<th>Type</th><th>Artifact</th><th>Lineage</th></tr></thead>`;
  return `<div class="dag-list">`
    + `<div class="dag-filters">${filterLabel}${chips}<span class="dag-filters-n">${shownN} of ${arts.length}</span></div>`
    + `<table class="dag-ltable">${thead}<tbody>${rows}</tbody></table></div>`;
}
// The CONNECTED COMPONENT of a node: every artifact reachable from it along `derived_from` edges in
// EITHER direction, recursively (its ancestors AND descendants, and theirs). Used to isolate a
// node's lineage subgraph — dim everything not connected to it.
// The clicked node's DIRECTIONAL lineage: itself + all transitive ANCESTORS (follow parents up to the
// roots) + all transitive DESCENDANTS (follow children down to the leaves). NOT the undirected
// connected component — walking sideways into a parent's other children would, in a graph where
// everything joins through shared models/results, light up the whole DAG and isolate nothing.
function dagConnectedIds(artifactId) {
  const arts = (traceData?.artifacts || []);
  const parents = new Map();  // id -> its derived_from parents
  const children = new Map(); // id -> ids that derive FROM it
  for (const a of arts) {
    parents.set(a.artifact_id, a.derived_from || []);
    for (const p of (a.derived_from || [])) {
      if (!children.has(p)) children.set(p, []);
      children.get(p).push(a.artifact_id);
    }
  }
  const keep = new Set([artifactId]);
  const walk = (start, adj) => {           // follow ONE direction transitively
    const stack = [start];
    while (stack.length) {
      const id = stack.pop();
      for (const nxt of (adj.get(id) || [])) if (!keep.has(nxt)) { keep.add(nxt); stack.push(nxt); }
    }
  };
  walk(artifactId, parents);               // ancestors (up)
  walk(artifactId, children);              // descendants (down)
  // If any kept node is a residual folded into the group box, keep the box too (collapsed or expanded).
  if (_dagGroupResiduals && arts.some(a => _isResidualArt(a) && keep.has(a.artifact_id))) {
    keep.add(RESIDUAL_GROUP_ID);
  }
  return keep;
}

// Isolate a set of artifact ids (dim everything else) — or pass null to SHOW ALL again.
function applyDagIsolation(keep) {
  const wrap = document.getElementById('dagInner');
  if (wrap) wrap.classList.toggle('isolating', !!keep);
  document.querySelectorAll('.dag-node, .dag-group').forEach(n => {
    n.classList.toggle('dag-dim', !!keep && !keep.has(n.getAttribute('data-artifact-id')));
  });
  document.querySelectorAll('.dag-edge').forEach(e => {
    const on = keep && keep.has(e.getAttribute('data-from')) && keep.has(e.getAttribute('data-to'));
    e.classList.toggle('dag-dim', !!keep && !on);
  });
  const showAll = document.getElementById('dagShowAll');
  if (showAll) showAll.style.display = keep ? '' : 'none';
}

/** Clear isolation + node selection (Show all). */
function clearDagIsolation() {
  applyDagIsolation(null);
  _selectedDAGNode = null;
  document.querySelectorAll('.dag-node.selected').forEach(n => n.classList.remove('selected'));
  const d = document.getElementById('dagDetail');
  if (d) d.style.display = 'none';
}

// --- Counterexample rendering (ported from the desktop's Counterexample.tsx) ------------------------
// ImandraX returns a refutation as an IML module of concrete bindings; parse it into a field→value
// table so a refutation reads as "the exact state that breaks it" instead of a wall of code.
function _ceSplitTop(s, sep) {
  const out = []; let depth = 0, cur = '';
  for (const ch of s) {
    if (ch === '{' || ch === '(' || ch === '[') depth++;
    else if (ch === '}' || ch === ')' || ch === ']') depth--;
    if (ch === sep && depth === 0) { out.push(cur); cur = ''; } else cur += ch;
  }
  if (cur.trim()) out.push(cur);
  return out;
}
function _ceParseValue(name, raw) {
  if (raw.startsWith('{') && raw.endsWith('}')) {
    const record = [];
    for (const part of _ceSplitTop(raw.slice(1, -1), ';')) {
      const eq = part.indexOf('=');
      if (eq < 0) continue;
      record.push({ field: part.slice(0, eq).trim(), value: part.slice(eq + 1).trim() });
    }
    if (record.length) return { name, record };
  }
  return { name, scalar: raw };
}
function parseCounterexample(ce) {
  if (typeof ce !== 'string') return null;
  let body = ce.trim();
  const mod = body.match(/^module\s+\w+\s*=\s*struct\b([\s\S]*)\bend\s*;?\s*$/);
  if (mod) body = mod[1];
  const re = /\blet\s+(?:rec\s+)?([A-Za-z_]\w*)\s*=\s*/g;
  const marks = []; let m;
  while ((m = re.exec(body))) marks.push({ name: m[1], start: m.index, valStart: re.lastIndex });
  if (!marks.length) return null;
  const bindings = [];
  for (let i = 0; i < marks.length; i++) {
    const end = i + 1 < marks.length ? marks[i + 1].start : body.length;
    const raw = body.slice(marks[i].valStart, end).trim().replace(/[;\s]+$/, '');
    if (raw) bindings.push(_ceParseValue(marks[i].name, raw));
  }
  return bindings.length ? bindings : null;
}
// Counterexample as a field→value table, with a raw-text fallback (<details>) — standalone (no host).
function counterexampleHtml(ce) {
  const text = typeof ce === 'string' ? ce : JSON.stringify(ce, null, 2);
  const parsed = parseCounterexample(ce);
  if (!parsed) return `<pre class="ad-pre">${esc(text)}</pre>`;
  let rows = '';
  for (const b of parsed) {
    if (b.record) {
      rows += `<tr class="ce-tr ce-tr-rec"><td class="ce-key">${esc(b.name)}</td><td class="ce-brace">{</td></tr>`;
      for (const f of b.record) rows += `<tr class="ce-tr ce-tr-field"><td class="ce-key ce-key-field">${esc(f.field)}</td><td class="ce-value mono">${esc(f.value)}</td></tr>`;
      rows += `<tr class="ce-tr ce-tr-rec"><td></td><td class="ce-brace">}</td></tr>`;
    } else {
      rows += `<tr class="ce-tr"><td class="ce-key">${esc(b.name)}</td><td class="ce-value mono">${esc(b.scalar)}</td></tr>`;
    }
  }
  return `<table class="ce-table"><tbody>${rows}</tbody></table>`
    + `<details class="ce-raw"><summary>Show raw</summary><pre class="ad-pre">${esc(text)}</pre></details>`;
}

// The verification detail for a VG/VR artifact: property, target, verdict, and the counterexample —
// pulling `property_name`/`target_symbol` from the parent VG when the clicked node is a VR.
function _verificationDetailHtml(art) {
  const p = art.payload || {};
  let prop = p.property_name, target = p.target_symbol || p.target_function;
  let status = p.status;
  if (!prop || !target) {  // a VR carries status; its property/target live on the parent VG
    for (const pid of (art.derived_from || [])) {
      const par = traceData._artifactMap?.[pid];
      const pp = par?.payload || {};
      if (par?.artifact_type === 'VerificationGoal') { prop = prop || pp.property_name; target = target || pp.target_symbol || pp.target_function; }
    }
  }
  const ce = p.counterexample || (p.result && (p.result.refuted?.counterexample
    || (typeof p.result.refuted === 'string' ? p.result.refuted : null)));
  let html = '';
  if (prop) html += `<div class="dd-field">Property: <span class="mono">${esc(prop)}</span></div>`;
  if (target) html += `<div class="dd-field">Target: <span class="mono">${esc(target)}</span></div>`;
  if (status) html += `<div class="dd-field">Verdict: <span class="dd-verdict dd-v-${esc(String(status).toLowerCase())}">${esc(status)}</span></div>`;
  if (ce) html += `<div class="dd-label">Counterexample</div>${counterexampleHtml(ce)}`;
  return html;
}

// ---- Region map (treemap with drill-down) — self-contained port of the desktop/extension region
// visualizer (visualize-regions.ts). The original used d3.treemap/hierarchy + d3-color from a CDN; we
// reimplement the squarified treemap + colour scale in vanilla JS so the viewer stays offline. --------
function _squarify(items, X, Y, W, H) {
  const nodes = items.slice().sort((a, b) => b.value - a.value);
  const totalV = nodes.reduce((s, n) => s + Math.max(1e-9, n.value), 0) || 1;
  const areas = nodes.map((n) => Math.max(1e-9, n.value) * (W * H) / totalV);
  const out = []; let free = { x: X, y: Y, w: W, h: H };
  const worst = (row, side) => {
    const s = row.reduce((a, b) => a + b, 0), mx = Math.max(...row), mn = Math.min(...row);
    return Math.max((side * side * mx) / (s * s), (s * s) / (side * side * mn));
  };
  let idx = 0;
  while (idx < areas.length) {
    const side = Math.min(free.w, free.h);
    let row = [areas[idx]], count = 1;
    while (idx + count < areas.length) {
      const next = row.concat(areas[idx + count]);
      if (worst(next, side) <= worst(row, side)) { row = next; count++; } else break;
    }
    const rowSum = row.reduce((a, b) => a + b, 0);
    if (free.w <= free.h) {
      const rowH = rowSum / free.w; let cx = free.x;
      for (let k = 0; k < row.length; k++) { const cw = row[k] / rowH; out.push({ x0: cx, y0: free.y, x1: cx + cw, y1: free.y + rowH, data: nodes[idx + k] }); cx += cw; }
      free = { x: free.x, y: free.y + rowH, w: free.w, h: free.h - rowH };
    } else {
      const colW = rowSum / free.h; let cy = free.y;
      for (let k = 0; k < row.length; k++) { const ch = row[k] / colW; out.push({ x0: free.x, y0: cy, x1: free.x + colW, y1: cy + ch, data: nodes[idx + k] }); cy += ch; }
      free = { x: free.x + colW, y: free.y, w: free.w - colW, h: free.h };
    }
    idx += row.length;
  }
  return out;
}
function _rmColor(t) {  // mint → teal, matching the original palette
  const a = [0xe9, 0xf7, 0xf1], b = [0x48, 0xb8, 0x94];
  const c = a.map((v, i) => Math.round(v + (b[i] - v) * t));
  return `rgb(${c[0]},${c[1]},${c[2]})`;
}
function _regionCells(art) {
  const p = art.payload || {};
  const grouped = p.regions || art.regions;
  let cells = [];
  if (Array.isArray(grouped) && grouped.length && grouped[0] && grouped[0].regions) {
    let best = grouped[0];
    for (const g of grouped) if ((g.regions?.length || 0) > (best.regions?.length || 0)) best = g;
    cells = best.regions;
  } else if (Array.isArray(grouped)) cells = grouped;
  return (cells || []).map((r, i) => ({
    label: r.label_path || r.labelPath || r.id || ('R' + (i + 1)),
    invariant: r.invariant || '',
    constraints: Array.isArray(r.constraints) ? r.constraints : [],
    condition: r.condition || (Array.isArray(r.constraints) ? r.constraints[0] : '') || '',
  }));
}

// Region cells from a decomposition object (the shape carried on an action's `decomposition` detail),
// normalized to the same {label, invariant, constraints, condition} shape as _regionCells.
function _decompCells(dec) {
  return ((dec && dec.regions) || []).map((r, i) => ({
    label: r.label_path || r.labelPath || r.id || ('R' + (i + 1)),
    invariant: r.invariant || '',
    constraints: Array.isArray(r.constraints) ? r.constraints : [],
    condition: r.condition || (Array.isArray(r.constraints) ? r.constraints[0] : '') || '',
  }));
}

// Compact, static treemap of region cells — the SAME squarified/coloured tiles as the full region map
// (openRegionMap), for inline previews (e.g. an action's decomposition detail). Flat (no zoom); each
// tile carries a native tooltip with its constraint/invariant. Replaces the old Voronoi preview.
function _regionPreviewTreemap(container, cells, W, H) {
  const SVGNS = 'http://www.w3.org/2000/svg', PAD = 4;
  const svg = document.createElementNS(SVGNS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
  svg.setAttribute('class', 'rmt-preview');
  svg.setAttribute('width', '100%');
  const items = cells.map((c) => ({ value: 1, cell: c }));
  const m = items.length;
  _squarify(items, PAD, PAD, W - 2 * PAD, H - 2 * PAD).forEach((t, i) => {
    const c = t.data.cell, w = t.x1 - t.x0, h = t.y1 - t.y0;
    const g = document.createElementNS(SVGNS, 'g');
    const rect = document.createElementNS(SVGNS, 'rect');
    rect.setAttribute('x', t.x0); rect.setAttribute('y', t.y0);
    rect.setAttribute('width', Math.max(0, w)); rect.setAttribute('height', Math.max(0, h)); rect.setAttribute('rx', 4);
    rect.setAttribute('fill', _rmColor((i + 0.5) / Math.max(1, m))); rect.setAttribute('fill-opacity', 0.9);
    rect.setAttribute('stroke', '#c3cdd6'); rect.setAttribute('stroke-width', 1);
    g.appendChild(rect);
    const title = document.createElementNS(SVGNS, 'title');
    title.textContent = `R${String(c.label).replace(/^R/, '')}`
      + (c.invariant ? `\n${c.invariant}` : '')
      + ((c.constraints && c.constraints.length) ? `\n${c.constraints.join(' ∧ ')}` : '');
    g.appendChild(title);
    if (w > 34 && h > 16) {
      const t1 = document.createElementNS(SVGNS, 'text'); t1.setAttribute('x', t.x0 + 6); t1.setAttribute('y', t.y0 + 15);
      t1.setAttribute('fill', '#1a1d21'); t1.setAttribute('pointer-events', 'none'); t1.setAttribute('style', 'font:600 11px ui-monospace,Menlo,monospace');
      t1.textContent = 'R' + String(c.label).replace(/^R/, ''); g.appendChild(t1);
      const sub = (c.constraints && c.constraints[0]) || c.condition || '';
      if (sub && h > 30) {
        const maxch = Math.max(3, Math.floor((w - 12) / 6));
        const t2 = document.createElementNS(SVGNS, 'text'); t2.setAttribute('x', t.x0 + 6); t2.setAttribute('y', t.y0 + 29);
        t2.setAttribute('fill', '#6b727b'); t2.setAttribute('pointer-events', 'none'); t2.setAttribute('style', 'font:400 9.5px ui-monospace,Menlo,monospace');
        t2.textContent = sub.length > maxch ? sub.slice(0, maxch - 1) + '…' : sub; g.appendChild(t2);
      }
    }
    svg.appendChild(g);
  });
  container.innerHTML = '';
  container.appendChild(svg);
}
// Open the interactive region map for a Decomp artifact in a modal overlay.
// Remove any open individual-artifact overlay (region map / verification / residual). Called before
// opening a new one so switching between individual-view tabs (same iframe) doesn't stack overlays.
function _closeArtifactOverlays() {
  document.querySelectorAll('.rmap-overlay').forEach((e) => e.remove());
}

function openRegionMap(artifactId) {
  _closeArtifactOverlays();
  const art = traceData?._artifactMap?.[artifactId];
  const cells = art ? _regionCells(art) : [];
  if (!cells.length) return;
  const SVGNS = 'http://www.w3.org/2000/svg', W = 900, H = 640, PAD = 6;
  const seg = (l) => String(l).replace(/^R/, '').split('.');
  const mk = (s, path, parent) => ({ seg: s, path, kids: new Map(), region: null, parent, leaves: 0 });
  const root = mk('', [], null);
  cells.forEach((reg) => { let n = root; seg(reg.label).forEach((s, d, arr) => { if (!n.kids.has(s)) n.kids.set(s, mk(s, arr.slice(0, d + 1), n)); n = n.kids.get(s); }); n.region = reg; });
  (function count(n) { if (n.region) { n.leaves = 1; return 1; } let t = 0; n.kids.forEach((k) => { t += count(k); }); n.leaves = t; return t; })(root);
  const collapse = (n) => { let x = n; while (x.kids.size === 1 && !x.region) x = x.kids.values().next().value; return x; };
  let current = collapse(root);

  const tableRows = cells.slice().sort((a, b) => String(a.label).localeCompare(String(b.label), undefined, { numeric: true }))
    .map((r) => `<tr><td class="rmt-lbl mono">${esc(r.label)}</td>`
      + `<td class="rmt-inv mono">${esc(r.invariant || '')}</td>`
      + `<td class="rmt-cons mono">${(r.constraints || []).map(esc).join(' ∧ ') || '(always)'}</td></tr>`).join('');
  const ov = document.createElement('div');
  // Embedded in a host pane (desktop) → fill it (no backdrop/centered card), so the region map IS the
  // artifact view rather than a modal floating over the DAG behind it.
  ov.className = 'rmap-overlay' + (window.__ponensEmbedded ? ' rmap-embedded' : '');
  ov.innerHTML = `<div class="rmap-modal"><div class="rmap-head">`
    + `<span class="rmap-title">Region map — ${esc(art.name || art.artifact_id)} · ${cells.length} regions</span>`
    + `<button class="rmap-close" title="Close (Esc)">✕</button></div>`
    + `<div class="rmap-crumbs"></div>`
    + `<div class="rmap-body"><svg class="rmap-chart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet"></svg>`
    + `<div class="rmap-detail"></div></div>`
    + `<details class="rmap-table-wrap"><summary>All ${cells.length} regions (table)</summary>`
    + `<table class="rmap-table"><thead><tr><th>Region</th><th>Invariant</th><th>Constraints</th></tr></thead>`
    + `<tbody>${tableRows}</tbody></table></details></div>`;
  document.body.appendChild(ov);
  const chart = ov.querySelector('.rmap-chart'), detailEl = ov.querySelector('.rmap-detail'), crumbsEl = ov.querySelector('.rmap-crumbs');
  const close = () => { ov.remove(); document.removeEventListener('keydown', onKey); };
  ov.querySelector('.rmap-close').onclick = close;
  ov.addEventListener('click', (e) => { if (e.target === ov) close(); });
  const onKey = (e) => { if (e.key === 'Escape') { const top = collapse(root); if (current !== top) { current = top; render(); } else close(); } };
  document.addEventListener('keydown', onKey);

  const detailHtml = (label, direct, contained, constraints, invariant, isGroup) => {
    let h = `<h3>Region ${esc(label)}</h3><div class="rmap-counts">Direct sub-regions: ${direct}</div><div class="rmap-counts">Contained regions: ${contained}</div>`;
    if (isGroup) h += `<p class="rmap-hint">Group — double-click the tile to zoom into its sub-regions.</p>`;
    else {
      h += `<div class="rmap-sec">Constraints</div>`;
      if (constraints && constraints.length) for (const c of constraints) h += `<pre>${esc(c)}</pre>`;
      else h += `<pre>(no constraints — always)</pre>`;
      h += `<div class="rmap-sec">Invariant</div><pre>${esc(invariant || '')}</pre>`;
    }
    detailEl.innerHTML = h;
  };
  const noSel = () => { detailEl.innerHTML = `<ul class="rmap-hintlist"><li>Solid tiles are leaf regions — click for constraints + invariant.</li><li>Dashed tiles are groups — double-click to zoom in.</li><li>Breadcrumb (or Esc) goes back up.</li></ul>`; };
  const crumbs = () => {
    const chain = []; let n = current; while (n) { chain.unshift(n); n = n.parent; }
    crumbsEl.innerHTML = '';
    chain.forEach((node, i) => {
      const s = document.createElement('span'); s.className = 'rmap-crumb' + (node === current ? ' cur' : '');
      s.textContent = i === 0 ? 'root' : node.seg; s.onclick = () => { current = node; render(); };
      crumbsEl.appendChild(s);
      if (i < chain.length - 1) { const sep = document.createElement('span'); sep.className = 'rmap-sep'; sep.textContent = '▸'; crumbsEl.appendChild(sep); }
    });
  };
  const show = (reg, node) => { const cons = (reg.constraints && reg.constraints.length) ? reg.constraints : (reg.condition ? [reg.condition] : []); detailHtml('R' + node.path.join('.'), 0, 1, cons, reg.invariant, false); };
  const showGroup = (node) => detailHtml(node.path.join('.'), node.kids.size, node.leaves, null, null, true);
  function render() {
    while (chart.firstChild) chart.removeChild(chart.firstChild);
    let items = Array.from(current.kids.values()).map(collapse);
    if (items.length === 0 && current.region) items = [current];
    const m = items.length;
    _squarify(items.map((n) => ({ value: Math.max(1, n.leaves), node: n })), PAD, PAD, W - 2 * PAD, H - 2 * PAD).forEach((t, i) => {
      const node = t.data.node, isLeaf = !!node.region, w = t.x1 - t.x0, h = t.y1 - t.y0;
      const g = document.createElementNS(SVGNS, 'g'); g.style.cursor = 'pointer';
      const rect = document.createElementNS(SVGNS, 'rect');
      rect.setAttribute('x', t.x0); rect.setAttribute('y', t.y0); rect.setAttribute('width', Math.max(0, w)); rect.setAttribute('height', Math.max(0, h)); rect.setAttribute('rx', 4);
      rect.setAttribute('fill', _rmColor((i + 0.5) / Math.max(1, m))); rect.setAttribute('fill-opacity', isLeaf ? 0.9 : 0.55);
      rect.setAttribute('stroke', '#c3cdd6'); rect.setAttribute('stroke-width', 1);
      if (!isLeaf) rect.setAttribute('stroke-dasharray', '5 3');
      g.appendChild(rect);
      const lbl = 'R' + node.path.join('.');
      if (w > 40 && h > 20) {
        const t1 = document.createElementNS(SVGNS, 'text'); t1.setAttribute('x', t.x0 + 8); t1.setAttribute('y', t.y0 + 17);
        t1.setAttribute('fill', '#1a1d21'); t1.setAttribute('pointer-events', 'none'); t1.setAttribute('style', 'font:600 12px ui-monospace,Menlo,monospace'); t1.textContent = lbl; g.appendChild(t1);
        const sub = isLeaf ? ((node.region.constraints && node.region.constraints[0]) || node.region.condition || '') : ('▸ ' + node.leaves + ' regions');
        if (sub && h > 34) {
          const maxch = Math.max(3, Math.floor((w - 14) / 6.2));
          const t2 = document.createElementNS(SVGNS, 'text'); t2.setAttribute('x', t.x0 + 8); t2.setAttribute('y', t.y0 + 32);
          t2.setAttribute('fill', '#6b727b'); t2.setAttribute('pointer-events', 'none'); t2.setAttribute('style', 'font:400 10px ui-monospace,Menlo,monospace');
          t2.textContent = sub.length > maxch ? sub.slice(0, maxch - 1) + '…' : sub; g.appendChild(t2);
        }
      }
      g.addEventListener('mouseenter', () => { rect.setAttribute('fill-opacity', isLeaf ? 1 : 0.72); if (isLeaf) show(node.region, node); else showGroup(node); });
      g.addEventListener('mouseleave', () => rect.setAttribute('fill-opacity', isLeaf ? 0.9 : 0.55));
      g.addEventListener('click', () => { if (isLeaf) show(node.region, node); else showGroup(node); });
      g.addEventListener('dblclick', () => { if (!isLeaf) { current = node; render(); } });
      chart.appendChild(g);
    });
    crumbs(); noSel();
  }
  render();
}

// ---- Verification page (goals table + IML gutter + source) — ported from the desktop's
// buildVerificationHtml. Uses the viewer's own highlightIML (no highlight.js / CDN). --------------------
const _VP_GLYPH = { proved: '✓', refuted: '✗', unknown: '?', failed: '⚠' };
function _imlGutterHtml(iml, goals) {
  const statuses = (goals || []).map((g) => g.status);
  const lines = String(iml || '').split('\n');
  let pending = null, vi = 0;
  const rows = lines.map((line, i) => {
    const cm = line.match(/\(\*\s*\b(PROVED|REFUTED|UNKNOWN|FAILED)\b/i);
    if (cm) pending = cm[1].toLowerCase();
    let mark = '';
    if (/^\s*verify\b/.test(line)) { mark = pending || statuses[vi] || 'unknown'; pending = null; vi += 1; }
    return `<tr><td class="vp-gmark ${mark}" title="${mark}">${mark ? (_VP_GLYPH[mark] || '') : ''}</td>`
      + `<td class="vp-gnum">${i + 1}</td>`
      + `<td class="vp-gcode">${highlightIML(line) || ' '}</td></tr>`;
  }).join('');
  return `<table class="vp-gutter"><tbody>${rows}</tbody></table>`;
}
// Open the verification page for a VerificationResult artifact whose payload carries {goals, iml, code}.
function openVerification(artifactId) {
  _closeArtifactOverlays();
  const art = traceData?._artifactMap?.[artifactId];
  const p = (art && art.payload) || {};
  const goals = p.goals || [];
  const fn = p.target_symbol || p.target_function || (art && art.name) || '';
  const proved = goals.filter((g) => g.status === 'proved').length;
  const badge = (s) => `<span class="vp-vb ${s}">${({ proved: '✓ proved', refuted: '✗ refuted', unknown: '? unknown', failed: '⚠ failed' })[s] || esc(s)}</span>`;
  const anyCe = goals.some((g) => g.counterexample);
  const rows = goals.map((g) => `<tr><td class="vp-prop">${esc(g.label)}</td><td>${badge(g.status)}</td>`
    + (anyCe ? `<td>${g.counterexample ? counterexampleHtml(g.counterexample) : ''}</td>` : '') + `</tr>`).join('');
  const table = goals.length
    ? `<table class="vp-goals"><thead><tr><th>Property</th><th>Verdict</th>${anyCe ? '<th>Counterexample</th>' : ''}</tr></thead><tbody>${rows}</tbody></table>`
    : '<div class="vp-empty">No verification goals.</div>';
  const imlBlock = p.iml ? `<div class="vp-sec">Model &amp; proofs (IML)</div><div class="vp-scroll">${_imlGutterHtml(p.iml, goals)}</div>` : '';
  const codeBlock = p.code ? `<div class="vp-sec">Original code</div><pre class="vp-pre">${esc(p.code)}</pre>` : '';

  const ov = document.createElement('div');
  ov.className = 'rmap-overlay' + (window.__ponensEmbedded ? ' rmap-embedded' : '');
  ov.innerHTML = `<div class="rmap-modal"><div class="rmap-head">`
    + `<span class="rmap-title">Verification — ${esc(fn)}${goals.length ? ` · ${proved}/${goals.length} proved` : ''}</span>`
    + `<button class="rmap-close" title="Close (Esc)">✕</button></div>`
    + `<div class="vp-body">${table}${imlBlock}${codeBlock}</div></div>`;
  document.body.appendChild(ov);
  const close = () => { ov.remove(); document.removeEventListener('keydown', onKey); };
  ov.querySelector('.rmap-close').onclick = close;
  ov.addEventListener('click', (e) => { if (e.target === ov) close(); });
  const onKey = (e) => { if (e.key === 'Escape') close(); };
  document.addEventListener('keydown', onKey);
}

// The full individual view for a Residual artifact (declared negative space) — the residual's own
// page: severity/status/kind, the gap statement, how to close it, where it bites, and what it touches.
// Mirrors openRegionMap / openVerification so the desktop can host it in its own tab.
function openResidual(artifactId) {
  _closeArtifactOverlays();
  const art = traceData?._artifactMap?.[artifactId];
  const r = (traceData?.residuals || []).find((x) => x.residual_id === artifactId)
    || (art ? _artifactToResidual(art) : null);
  if (!r) return;
  const col = dagTypeColor('Residual');
  const sev = (r.severity || 'info').toLowerCase();
  const sevColor = { critical: 'var(--red)', high: '#f59e0b', medium: '#eab308', low: 'var(--text-muted)', info: 'var(--text-dim)' }[sev] || 'var(--text-dim)';
  const status = (r.status || 'open').toLowerCase();
  const statusColor = { open: '#eab308', acknowledged: '#3b82f6', addressed: 'var(--green)', waived: 'var(--text-muted)' }[status] || 'var(--text-dim)';
  const kindLabel = { assumption: 'Assumption', unverified: 'Unverified claim', out_of_scope: 'Out of scope', limitation: 'Limitation', open_question: 'Open question', stale_evidence: 'Stale evidence' }[r.kind] || r.kind || 'Residual';
  const chip = (txt, c) => `<span class="rp-chip" style="color:${c};border-color:${c};">${esc(txt)}</span>`;

  let body = `<div class="rp-badges">${chip(sev.toUpperCase(), sevColor)}${chip(status, statusColor)}${chip(kindLabel, col.text)}`
    + (r.source ? chip(String(r.source).replace(/_/g, ' '), 'var(--text-dim)') : '')
    + (r.derived ? chip('derived', 'var(--text-muted)') : '') + `</div>`;
  if (r.statement) body += `<div class="rp-stmt">${esc(r.statement)}</div>`;
  if (r.suggested_check) body += `<div class="rp-sec">How to close it</div><div class="rp-check">${esc(r.suggested_check)}</div>`;
  if (r.rationale) body += `<div class="rp-sec">Rationale</div><div class="rp-field">${esc(r.rationale)}</div>`;
  if (r.justification) body += `<div class="rp-sec">${status === 'waived' ? 'Waiver' : 'Resolution'}</div><div class="rp-field">${esc(r.justification)}</div>`;

  // Where it bites + what it touches — the artifacts this gap anchors to.
  const anchors = [];
  if (r.target && r.target.target_type === 'artifact' && r.target.target_id) anchors.push(r.target.target_id);
  for (const id of (r.related_artifact_ids || [])) if (!anchors.includes(id)) anchors.push(id);
  if (anchors.length) {
    const clickable = !window.__ponensEmbedded;   // standalone: jump back into the graph; embedded: host owns nav
    const links = anchors.map((id) => {
      const a = traceData?._artifactMap?.[id];
      const label = (a && (a.name || id)) || id;
      return clickable
        ? `<button class="rp-anchor" data-id="${esc(id)}" title="Show ${esc(label)} in the graph">${esc(label)}</button>`
        : `<span class="rp-anchor rp-anchor-static">${esc(label)}</span>`;
    }).join('');
    body += `<div class="rp-sec">Where it bites</div><div class="rp-anchors">${links}</div>`;
  }
  // Which step surfaced it. "#22" alone makes the reader go hunting; the step's own label answers the
  // question on the card, and the button takes them to it. A residual with no introducing step says so
  // - an unattributed gap in an attribution record is worth showing, not hiding.
  if (r.introduced_by_action_id != null) {
    const aid = r.introduced_by_action_id;
    const jump = !window.__ponensEmbedded;   // embedded: the host owns navigation
    const label = esc(_actionLabel(aid));
    body += `<div class="rp-sec">Surfaced by</div><div class="rp-anchors">`
      + (jump ? `<button class="rp-anchor" data-action="${esc(String(aid))}" title="Show this step in the flow">${label}</button>`
              : `<span class="rp-anchor rp-anchor-static">${label}</span>`)
      + `</div>`;
  } else {
    body += `<div class="rp-meta">Surfaced by: not recorded</div>`;
  }

  const ov = document.createElement('div');
  ov.className = 'rmap-overlay' + (window.__ponensEmbedded ? ' rmap-embedded' : '');
  ov.innerHTML = `<div class="rmap-modal"><div class="rmap-head">`
    + `<span class="rmap-title" style="color:${col.text};">Residual — ${esc(r.residual_id)}</span>`
    + `<button class="rmap-close" title="Close (Esc)">✕</button></div>`
    + `<div class="rp-body">${body}</div></div>`;
  document.body.appendChild(ov);
  const close = () => { ov.remove(); document.removeEventListener('keydown', onKey); };
  ov.querySelector('.rmap-close').onclick = close;
  ov.addEventListener('click', (e) => { if (e.target === ov) close(); });
  ov.querySelectorAll('.rp-anchor[data-id]').forEach((b) => {
    b.onclick = () => { close(); switchView('dag'); selectDAGNode(b.getAttribute('data-id')); };
  });
  ov.querySelectorAll('.rp-anchor[data-action]').forEach((b) => {
    b.onclick = () => {
      close();
      const id = Number(b.getAttribute('data-action'));
      switchView('flow');
      selectAction(id);
      document.querySelector(`.action-card[data-action-id="${id}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    };
  });
  const onKey = (e) => { if (e.key === 'Escape') close(); };
  document.addEventListener('keydown', onKey);
}

// The decomposition detail for a Decomp artifact: each region's invariant + constraints (the concrete
// "edge cases"). Reads the grouped `regions: [{function, count, regions:[…]}]` shape (same as the
// desktop region map); falls back to just the region count. The full 2D region map is a larger port.
function _decompDetailHtml(art) {
  const p = art.payload || {};
  const grouped = p.regions || art.regions;
  let cells = [], fn = p.target_symbol || p.target_function || '';
  if (Array.isArray(grouped) && grouped.length) {
    let best = grouped[0];
    for (const g of grouped) if ((g.regions?.length || 0) > (best.regions?.length || 0)) best = g;
    fn = best.function || fn;
    cells = Array.isArray(best.regions) ? best.regions : [];
  } else if (Array.isArray(grouped)) {
    cells = grouped;  // tolerate a flat regions array
  }
  const count = p.region_count || p.regions_count || cells.length;
  let html = '';
  if (fn) html += `<div class="dd-field">Function: <span class="mono">${esc(fn)}</span></div>`;
  if (count) html += `<div class="dd-field">Regions: <span>${esc(String(count))}</span></div>`;
  if (cells.length) {
    html += `<div style="margin:8px 0 4px;"><button class="rmap-open-btn" onclick="event.stopPropagation();openRegionMap('${esc(art.artifact_id)}')">◲ Region map →</button></div>`;
  }
  if (cells.length) {
    html += `<div class="dd-label">Regions (edge cases)</div><div class="rg-list">`;
    cells.forEach((r, i) => {
      const label = r.label_path || r.labelPath || r.id || ('R' + (i + 1));
      const cons = Array.isArray(r.constraints) ? r.constraints : [];
      html += `<div class="rg-cell"><div class="rg-head">${esc(label)}</div>`;
      if (r.invariant) html += `<div class="rg-inv mono">${esc(r.invariant)}</div>`;
      if (cons.length) html += `<ul class="rg-cons">${cons.map((c) => `<li class="mono">${esc(c)}</li>`).join('')}</ul>`;
      html += `</div>`;
    });
    html += `</div>`;
  }
  return html;
}

function selectDAGNode(artifactId) {
  _selectedDAGNode = artifactId;
  document.querySelectorAll('.dag-node.selected').forEach(n => n.classList.remove('selected'));
  const node = document.querySelector(`.dag-node[data-artifact-id="${artifactId}"]`);
  if (node) node.classList.add('selected');

  // Check if it's a reference model
  const refModel = (traceData?.reference_models || []).find(rm => rm.reference_model_id === artifactId);
  // Residual (declared gap): a first-class 'Residual' artifact — render its payload as gap detail
  // rather than the generic artifact panel. (traceData.residuals is the projected surface.)
  const residual = (traceData?.residuals || []).find(r => r.residual_id === artifactId);
  const art = (refModel || residual) ? null : traceData._artifactMap?.[artifactId];

  // Isolate the clicked node's lineage. A residual isn't in the artifact graph, so isolate on the
  // artifact it targets (its lineage) plus the residual node itself.
  if (residual) {
    const tgt = residual.target?.target_type === 'artifact' ? residual.target.target_id : (residual.related_artifact_ids || [])[0];
    const keep = tgt ? dagConnectedIds(tgt) : new Set();
    keep.add(artifactId);
    applyDagIsolation(keep);
  } else {
    applyDagIsolation(dagConnectedIds(artifactId));
  }

  if (!art && !refModel && !residual) return;
  const detail = document.getElementById('dagDetail');
  detail.style.display = '';

  if (residual) {
    const col = dagTypeColor('Residual');
    const sev = residual.severity || 'info';
    const sevColor = { critical: 'var(--red)', high: '#f59e0b', medium: '#eab308', low: 'var(--text-muted)', info: 'var(--text-dim)' }[sev] || 'var(--text-dim)';
    let h = `<h3 style="color:${col.text};">${esc(residual.kind || 'residual')}</h3>`;
    h += `<div class="dd-field"><span class="dn-type" style="background:${col.border}33;color:${col.text};display:inline-block;margin-bottom:4px;">Residual</span></div>`;
    h += `<div class="dd-field">Severity: <span class="dd-verdict" style="color:${sevColor};border:1px solid ${sevColor};border-radius:5px;padding:1px 6px;">${esc(sev)}</span></div>`;
    h += `<div class="dd-field">Status: <span>${esc(residual.status || 'open')}</span></div>`;
    h += `<div class="dd-field">ID: <span>${esc(residual.residual_id)}</span></div>`;
    if (residual.statement) h += `<div class="dd-field" style="margin-top:6px;">${esc(residual.statement)}</div>`;
    if (residual.suggested_check) { h += `<div class="dd-label">Suggested check</div><div class="dd-field">${esc(residual.suggested_check)}</div>`; }
    // This branch returns before the generic artifact panel below, which is where `Producer` and
    // `Derived From` are rendered - so a residual selected here showed severity, status and a
    // statement and nothing about where it came from, while every other artifact showed both.
    const aid = residual.introduced_by_action_id;
    h += `<div class="dd-label">Surfaced by</div>`;
    if (aid != null) {
      h += `<div class="dd-field" style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">`
        + `<span>${esc(_actionLabel(aid))}</span>`
        + `<button onclick="event.stopPropagation();switchView('flow');selectAction(${aid});`
        + `document.querySelector('.action-card[data-action-id=&quot;${aid}&quot;]')?.scrollIntoView({behavior:'smooth',block:'center'});"`
        + ` style="background:var(--bg-deep);border:1px solid var(--accent);color:var(--accent);font-size:10px;`
        + `padding:2px 8px;border-radius:4px;cursor:pointer;white-space:nowrap;">View in Flow \u2192</button></div>`;
    } else {
      h += `<div class="dd-field" style="color:var(--text-dim);">not recorded</div>`;
    }
    const rlines = _resolutionLines(residual, false);
    if (rlines.length) {
      h += `<div class="dd-label">How it was closed</div>`;
      for (const x of rlines) {
        h += `<div class="dd-field"${x.last ? '' : ' style="opacity:.6;"'}>`
          + `<b>${x.last ? '' : 'superseded &middot; '}${x.head}</b>`
          + (x.why ? `<div style="margin-top:2px;">${x.why}</div>` : '')
          + (x.evidence ? `<div style="margin-top:2px;">${x.evidence}</div>` : '')
          + `</div>`;
      }
    }
    // What it bites: the artifact it is about, plus anything related - each selectable here.
    const anchors = [];
    if (residual.target?.target_type === 'artifact' && residual.target.target_id) anchors.push(residual.target.target_id);
    for (const id of (residual.related_artifact_ids || [])) if (id && !anchors.includes(id)) anchors.push(id);
    if (anchors.length) {
      h += `<div class="dd-label">Where it bites</div><div class="dd-field" style="display:flex;gap:6px;flex-wrap:wrap;">`
        + anchors.map((id) => `<button onclick="event.stopPropagation();selectDAGNode('${esc(id)}');"`
            + ` title="Show ${esc(_artifactLabel(id))} in the graph"`
            + ` style="background:var(--bg-deep);border:1px solid var(--border);color:var(--text-secondary);`
            + `font-size:10px;padding:2px 8px;border-radius:4px;cursor:pointer;">${esc(_artifactLabel(id))}</button>`).join('')
        + `</div>`;
    }
    detail.innerHTML = h;
    return;
  }

  if (refModel) {
    // Render reference model detail
    const col = dagTypeColor('ReferenceModel');
    let html = `<h3 style="color:${col.text};">${esc(refModel.name)}</h3>`;
    html += `<div class="dd-field"><span class="dn-type" style="background:${col.border}33;color:${col.text};display:inline-block;margin-bottom:4px;">ReferenceModel</span></div>`;
    html += `<div class="dd-field">ID: <span>${esc(refModel.reference_model_id)}</span></div>`;
    html += `<div class="dd-field">Domain: <span>${esc(refModel.domain)}</span></div>`;
    if (refModel.version) html += `<div class="dd-field">Version: <span>${esc(refModel.version)}</span></div>`;
    if (refModel.source) html += `<div class="dd-field">Source: <span>${esc(refModel.source)}</span></div>`;
    if (refModel.description) html += `<div class="dd-field" style="margin-top:6px;font-size:11px;">${esc(refModel.description)}</div>`;
    if (refModel.verification_goals?.length) {
      html += `<div class="dd-field" style="margin-top:6px;">VGs: <span>${refModel.verification_goals.length} reference goals</span></div>`;
    }
    html += `<div style="margin-top:10px;">
      <button onclick="event.stopPropagation();openModal('refmodels');" style="background:var(--bg-deep);border:1px solid var(--accent);color:var(--accent);font-size:10px;padding:4px 10px;border-radius:4px;cursor:pointer;display:flex;align-items:center;gap:4px;">
        Open Reference Model \u2192
      </button>
    </div>`;

    // Show downstream artifacts that depend on this reference model
    const allArts = traceData.artifacts || [];
    const downstream = allArts.filter(a => (a.derived_from || []).includes(artifactId));
    if (downstream.length) {
      html += `<div class="dd-label">Used By</div>`;
      for (const d of downstream) {
        html += `<div class="dd-field" style="cursor:pointer;color:var(--accent);" onclick="selectDAGNode('${esc(d.artifact_id)}')" title="${esc(d.name || d.artifact_id)}">\u2192 ${esc(dagShortName(d.name || d.artifact_id))}</div>`;
      }
    }

    detail.innerHTML = html;
    return;
  }

  const col = dagTypeColor(art.artifact_type);
  const rawName = art.name || art.artifact_id;
  const shortName = dagShortName(rawName);
  let html = `<h3 style="color:${col.text};overflow-wrap:anywhere;" title="${esc(rawName)}">${esc(shortName)}</h3>`;
  if (shortName !== rawName) html += `<div class="dd-field" style="font-size:10px;color:var(--text-dim);word-break:break-all;">${esc(rawName)}</div>`;
  html += `<div class="dd-field"><span class="dn-type" style="background:${col.border}33;color:${col.text};display:inline-block;margin-bottom:4px;">${esc(dagTypeLabel(art.artifact_type))}</span></div>`;
  html += `<div class="dd-field">ID: <span>${esc(art.artifact_id)}</span></div>`;
  if (art.revision) html += `<div class="dd-field">Revision: <span>${art.revision}</span></div>`;
  if (art.format) html += `<div class="dd-field">Format: <span>${esc(art.format)}</span></div>`;
  if (art.producer_action_id != null) html += `<div class="dd-field" style="display:flex;align-items:center;gap:6px;">Producer: <span>Action #${art.producer_action_id}</span> <button onclick="event.stopPropagation();switchView('flow');selectAction(${art.producer_action_id});document.querySelector('.action-card[data-action-id=&quot;${art.producer_action_id}&quot;]')?.scrollIntoView({behavior:'smooth',block:'center'});" style="background:var(--bg-deep);border:1px solid var(--accent);color:var(--accent);font-size:10px;padding:2px 8px;border-radius:4px;cursor:pointer;white-space:nowrap;">View in Flow \u2192</button></div>`;
  if (art.summary) html += `<div class="dd-field" style="margin-top:6px;">${esc(art.summary)}</div>`;

  // Rich verification detail in-viewer (property / target / verdict / counterexample) — so the
  // standalone viewer shows it too, not only the desktop host via __ponensOpenResult.
  if (['VerificationResult', 'VerificationGoal'].includes(art.artifact_type)) {
    html += _verificationDetailHtml(art);
  }
  if (['Decomp', 'Decomposition'].includes(art.artifact_type)) {
    html += _decompDetailHtml(art);
  }

  // Host embedding (desktop): action buttons. "View result" opens the RICH per-type view (region
  // map / verification / counterexample) for result artifacts; "Open file" opens the raw artifact.
  const RICH_RESULT = ['StateSpaceAnalysisResult', 'VerificationResult', 'VerificationGoal', 'ConformanceResult'];
  const canViewResult = typeof window.__ponensOpenResult === 'function'
    && RICH_RESULT.includes(art.artifact_type) && /^fr\d+/.test(String(art.artifact_id));
  if (canViewResult || typeof window.__ponensOpenArtifact === 'function') {
    html += '<div style="margin-top:8px;display:flex;gap:6px;flex-wrap:wrap;">';
    if (canViewResult) {
      html += `<button onclick="event.stopPropagation();window.__ponensOpenResult('${esc(art.artifact_id)}');" style="background:var(--accent);border:1px solid var(--accent);color:var(--bg-deep);font-size:10px;font-weight:600;padding:4px 10px;border-radius:4px;cursor:pointer;">View result \u2192</button>`;
    }
    if (typeof window.__ponensOpenArtifact === 'function') {
      html += `<button onclick="event.stopPropagation();window.__ponensOpenArtifact('${esc(art.artifact_id)}');" style="background:var(--bg-deep);border:1px solid var(--accent);color:var(--accent);font-size:10px;padding:4px 10px;border-radius:4px;cursor:pointer;">Open file \u2192</button>`;
    }
    html += '</div>';
  }

  if (art.derived_from?.length) {
    html += `<div class="dd-label">Derived From</div>`;
    for (const pid of art.derived_from) {
      const parent = traceData._artifactMap?.[pid];
      const refParent = (traceData?.reference_models || []).find(rm => rm.reference_model_id === pid);
      const parentName = parent?.name || refParent?.name || pid;
      html += `<div class="dd-field" style="cursor:pointer;color:var(--accent);" onclick="selectDAGNode('${esc(pid)}')" title="${esc(parentName)}">\u2190 ${esc(dagShortName(parentName))}</div>`;
    }
  }
  if (art.supersedes) {
    const sup = traceData._artifactMap?.[art.supersedes];
    html += `<div class="dd-label">Supersedes</div>`;
    html += `<div class="dd-field" style="cursor:pointer;color:var(--yellow-bright);" onclick="selectDAGNode('${esc(art.supersedes)}')" title="${esc(sup?.name || art.supersedes)}">\u21BB ${esc(dagShortName(sup?.name || art.supersedes))}</div>`;
  }

  // Show downstream
  const downstream = (traceData.artifacts || []).filter(a => (a.derived_from || []).includes(artifactId));
  if (downstream.length) {
    html += `<div class="dd-label">Consumed By</div>`;
    for (const d of downstream) {
      html += `<div class="dd-field" style="cursor:pointer;color:var(--accent);" onclick="selectDAGNode('${esc(d.artifact_id)}')" title="${esc(d.name || d.artifact_id)}">\u2192 ${esc(dagShortName(d.name || d.artifact_id))}</div>`;
    }
  }

  detail.innerHTML = html;
}

// ============================================================
// Reasoning Funnel View
// ============================================================
function renderFunnelView() {
  const el = document.getElementById('view-funnel');
  const actions = traceData?.actions || [];
  const artifacts = traceData?.artifacts || [];

  // Count by stage — use both inline (v1.0) and artifact-based (v1.1) detection
  const formalizations = actions.filter(a => a.formalization);
  const vgDefs = actions.filter(a => a.vg_defined);
  const verifications = actions.filter(a => a.vg_result);
  const decompositions = actions.filter(a => a.decomposition);
  const testGens = actions.filter(a => a.generated_tests);

  // VG result breakdown
  const proved = verifications.filter(a => a.vg_result?.status === 'proved');
  const refuted = verifications.filter(a => a.vg_result?.status === 'refuted');
  const sat = verifications.filter(a => a.vg_result?.status === 'sat');
  const unknown = verifications.filter(a => a.vg_result?.status === 'unknown');

  // Total tests generated
  const totalTests = testGens.reduce((s, a) => s + (a.generated_tests?.tests?.length || 0), 0);
  // Total regions
  const totalRegions = decompositions.reduce((s, a) => s + (a.decomposition?.regions?.length || 0), 0);

  // Count properties proved (from batch VGs)
  let totalPropsProved = 0;
  for (const a of proved) {
    const props = a.vg_result?.result?.proved?.properties;
    totalPropsProved += props ? props.filter(p => p.status === 'proved').length : 1;
  }

  const stages = [
    { label: 'Formal Model', count: formalizations.length, color: '#7c3aed', icon: '\u{1F4D0}' },
    { label: 'Goals Defined', count: vgDefs.length, color: '#6366f1', icon: '\u{1F3AF}' },
    { label: 'Verifications', count: verifications.length, color: '#22c55e', icon: '\u{2696}\uFE0F' },
    { label: 'Edge Cases', count: decompositions.length, color: '#eab308', icon: '\u{1F9E9}' },
    { label: 'Test Generations', count: testGens.length, color: '#06b6d4', icon: '\u{1F9EA}' },
  ];

  const maxCount = Math.max(...stages.map(s => s.count), 1);

  let html = `<h2 style="font-size:14px;font-weight:600;color:var(--text-dim);text-transform:uppercase;letter-spacing:0.06em;margin-bottom:20px;">Formal Reasoning Funnel</h2>`;

  // Bar chart
  html += `<div class="funnel-stages">`;
  stages.forEach((s, i) => {
    // no arrows between bars
    const barH = Math.max(8, (s.count / maxCount) * 180);
    html += `<div class="funnel-stage">
      <div class="funnel-bar-wrap">
        <div class="funnel-bar" style="height:${barH}px;background:${s.color}33;border:2px solid ${s.color};">
          <div class="funnel-count" style="color:${s.color};">${s.count}</div>
        </div>
      </div>
      <div class="funnel-label">${s.icon} ${esc(s.label)}</div>
    </div>`;
  });
  html += `</div>`;

  // Breakdown cards
  html += `<div class="funnel-breakdown">`;

  // Verification outcomes
  html += `<div class="funnel-breakdown-card">
    <h4>Verification Outcomes</h4>
    <div class="fb-row"><span class="fb-icon">\u2705</span><span class="fb-label">Proved</span><span class="fb-count clr-green">${proved.length}</span></div>
    <div class="fb-row"><span class="fb-icon">\u274C</span><span class="fb-label">Refuted</span><span class="fb-count clr-red">${refuted.length}</span></div>
    <div class="fb-row"><span class="fb-icon">\u{1F50D}</span><span class="fb-label">Instance (sat)</span><span class="fb-count clr-blue">${sat.length}</span></div>
    ${unknown.length ? `<div class="fb-row"><span class="fb-icon">\u2753</span><span class="fb-label">Unknown</span><span class="fb-count clr-yellow">${unknown.length}</span></div>` : ''}
    <div style="border-top:1px solid #334155;margin-top:6px;padding-top:6px;">
      <div class="fb-row"><span class="fb-icon">\u{1F3C6}</span><span class="fb-label">Properties proved</span><span class="fb-count clr-green">${totalPropsProved}</span></div>
    </div>
  </div>`;

  // Decomposition & tests
  html += `<div class="funnel-breakdown-card">
    <h4>Coverage</h4>
    <div class="fb-row"><span class="fb-icon">\u{1F9E9}</span><span class="fb-label">Total regions</span><span class="fb-count">${totalRegions}</span></div>
    <div class="fb-row"><span class="fb-icon">\u{1F9EA}</span><span class="fb-label">Total tests</span><span class="fb-count">${totalTests}</span></div>
    ${totalRegions > 0 ? `<div class="fb-row"><span class="fb-icon">\u{1F4CA}</span><span class="fb-label">Tests/region</span><span class="fb-count">${(totalTests / totalRegions).toFixed(1)}</span></div>` : ''}
  </div>`;

  // Execution stats (v1.1)
  const reasoningActions = actions.filter(a => a.category === 'reasoning' && a.execution?.duration_ms);
  if (reasoningActions.length) {
    const totalMs = reasoningActions.reduce((s, a) => s + a.execution.duration_ms, 0);
    const engines = [...new Set(reasoningActions.map(a => a.execution.tool).filter(Boolean))];
    html += `<div class="funnel-breakdown-card">
      <h4>Execution</h4>
      <div class="fb-row"><span class="fb-icon">\u23F1</span><span class="fb-label">Total reasoning time</span><span class="fb-count">${(totalMs / 1000).toFixed(1)}s</span></div>
      <div class="fb-row"><span class="fb-icon">\u{2699}\uFE0F</span><span class="fb-label">Reasoning steps</span><span class="fb-count">${reasoningActions.length}</span></div>
      <div class="fb-row"><span class="fb-icon">\u{1F4A1}</span><span class="fb-label">Avg per step</span><span class="fb-count">${Math.round(totalMs / reasoningActions.length)}ms</span></div>
      ${engines.length ? `<div style="border-top:1px solid #334155;margin-top:6px;padding-top:6px;">
        <div class="fb-row"><span class="fb-icon">\u{1F527}</span><span class="fb-label">Engines</span><span class="fb-count">${engines.map(e => esc(e)).join(', ')}</span></div>
      </div>` : ''}
    </div>`;
  }

  // Formalization status
  const transparentCount = formalizations.filter(a => a.formalization?.status === 'transparent').length;
  const opaqueCount = formalizations.filter(a => a.formalization?.status === 'opaque').length;
  const failedCount = formalizations.filter(a => a.formalization?.status === 'failed').length;
  if (formalizations.length) {
    html += `<div class="funnel-breakdown-card">
      <h4>Formalization Quality</h4>
      <div class="fb-row"><span class="fb-icon clr-green">\u25CF</span><span class="fb-label">Transparent</span><span class="fb-count clr-green">${transparentCount}</span></div>
      ${opaqueCount ? `<div class="fb-row"><span class="fb-icon clr-yellow">\u25CF</span><span class="fb-label">Opaque</span><span class="fb-count clr-yellow">${opaqueCount}</span></div>` : ''}
      ${failedCount ? `<div class="fb-row"><span class="fb-icon clr-red">\u25CF</span><span class="fb-label">Failed</span><span class="fb-count clr-red">${failedCount}</span></div>` : ''}
    </div>`;
  }

  html += `</div>`;

  // Reasoning steps list with links to Flow
  const stageGroups = [
    { label: 'Formal Model', actions: formalizations, color: 'var(--purple)' },
    { label: 'Goals Defined', actions: vgDefs, color: 'var(--accent)' },
    { label: 'Verifications', actions: verifications, color: 'var(--green)' },
    { label: 'Edge Cases', actions: decompositions, color: 'var(--yellow-bright)' },
    { label: 'Test Generations', actions: testGens, color: 'var(--cyan)' },
  ];

  const hasSteps = stageGroups.some(g => g.actions.length > 0);
  if (hasSteps) {
    html += `<h2 style="font-size:14px;font-weight:600;color:var(--text-dim);text-transform:uppercase;letter-spacing:0.06em;margin:28px 0 14px 0;">Reasoning Steps</h2>`;
    html += `<div style="display:flex;flex-wrap:wrap;gap:16px;">`;

    for (const group of stageGroups) {
      if (!group.actions.length) continue;
      html += `<div class="funnel-breakdown-card" style="min-width:220px;">
        <h4 style="border-left:3px solid ${group.color};padding-left:8px;">${group.label}</h4>`;
      for (const a of group.actions) {
        const statusBadge = a.vg_result ? `<span class="badge badge-${a.vg_result.status}" style="font-size:8px;margin-left:6px;">${a.vg_result.status}</span>` :
          a.formalization ? `<span class="badge badge-${a.formalization.status}" style="font-size:8px;margin-left:6px;">${a.formalization.status}</span>` : '';
        html += `<div class="fb-row" style="cursor:pointer;" onclick="switchView('flow');selectAction(${a.id});document.querySelector('.action-card[data-action-id=&quot;${a.id}&quot;]')?.scrollIntoView({behavior:'smooth',block:'center'});">
          <span class="fb-icon" style="font-size:10px;color:var(--text-dim);">#${a.id}</span>
          <span class="fb-label" style="flex:1;font-size:11px;">${esc(a.label)}${statusBadge}</span>
          <span style="color:var(--accent);font-size:10px;">\u2192</span>
        </div>`;
      }
      html += `</div>`;
    }

    html += `</div>`;
  }

  el.innerHTML = html;
}

// ============================================================
// Policy rendering helpers
// ============================================================
function renderSelector(sel) {
  if (!sel || !Object.keys(sel).length) return '<span style="color:#64748b;font-size:10px;">all actions</span>';
  let html = '<div class="pc-selector-table">';
  for (const [k, v] of Object.entries(sel)) {
    if (Array.isArray(v)) {
      html += `<span class="pc-selector-chip"><span class="sc-key">${esc(k)}:</span> <span class="sc-val">${v.map(x => esc(x)).join(', ')}</span></span>`;
    } else {
      html += `<span class="pc-selector-chip"><span class="sc-key">${esc(k)}:</span> <span class="sc-val">${esc(String(v))}</span></span>`;
    }
  }
  html += '</div>';
  return html;
}

function highlightLTL(formula) {
  if (!formula) return '';
  // Temporal operators
  let html = esc(formula);
  // Order matters: longer tokens first
  const ops = [
    // Temporal operators — scoped variants first (longer match)
    [/\bP_target\b/g, '<span class="ltl-op">P<sub>target</sub></span>'],
    [/\bP_chain\b/g, '<span class="ltl-op">P<sub>chain</sub></span>'],
    [/\bH_target\b/g, '<span class="ltl-op">H<sub>target</sub></span>'],
    [/\bH_chain\b/g, '<span class="ltl-op">H<sub>chain</sub></span>'],
    [/\bS_last\b/g, '<span class="ltl-op">S<sub>last</sub></span>'],
    // Standard temporal operators
    [/\bG\b/g, '<span class="ltl-op">G</span>'],        // Globally (always)
    [/\bF\b/g, '<span class="ltl-op">F</span>'],        // Finally (eventually)
    [/\bX\b/g, '<span class="ltl-op">X</span>'],        // Next
    [/\bU\b/g, '<span class="ltl-op">U</span>'],        // Until
    [/\bP\b/g, '<span class="ltl-op">P</span>'],        // Previously (past)
    [/\bH\b/g, '<span class="ltl-op">H</span>'],        // Historically (past)
    [/\bS\b/g, '<span class="ltl-op">S</span>'],        // Since (past)
    // Logical connectives (Unicode)
    [/¬/g, '<span class="ltl-logic">\u00AC</span>'],
    [/∧/g, '<span class="ltl-logic">\u2227</span>'],
    [/∨/g, '<span class="ltl-logic">\u2228</span>'],
    [/\u2192/g, '<span class="ltl-logic">\u2192</span>'],
    [/↔/g, '<span class="ltl-logic">\u2194</span>'],
    // Set/quantifier operators
    [/∀/g, '<span class="ltl-logic">\u2200</span>'],
    [/∃!/g, '<span class="ltl-logic">\u2203!</span>'],
    [/∃/g, '<span class="ltl-logic">\u2203</span>'],
    [/∈/g, '<span class="ltl-logic">\u2208</span>'],
    [/≠/g, '<span class="ltl-logic">\u2260</span>'],
    [/∅/g, '<span class="ltl-logic">\u2205</span>'],
    // Parentheses
    [/\(/g, '<span class="ltl-paren">(</span>'],
    [/\)/g, '<span class="ltl-paren">)</span>'],
    [/\{/g, '<span class="ltl-paren">{</span>'],
    [/\}/g, '<span class="ltl-paren">}</span>'],
    [/\[/g, '<span class="ltl-paren">[</span>'],
    [/\]/g, '<span class="ltl-paren">]</span>'],
  ];
  for (const [re, rep] of ops) html = html.replace(re, rep);

  // Known action/artifact types as propositions
  const types = ['EditFile','ReadFile','ReadDocumentation','SearchCode','AnalyzeCode',
    'GitCommit','RunTests','DeleteFile','CreateFile','TypeCheck','Lint',
    'VerificationGoal','VerificationResult','IMLModel','Decomposition',
    'GeneratedTests','UserApproval','Formalize','Verify','DefineVG'];
  for (const t of types) {
    html = html.replace(new RegExp(`\\b${t}\\b`, 'g'), `<span class="ltl-prop">${t}</span>`);
  }

  // Known predicates/fields
  const preds = ['completed','failed','proved','sat','refuted','unknown',
    'gateway','action','high_stakes_path','start_event','end_event',
    'rationale','files_modified','target','inputs','outputs',
    'ancestors','derived_from','target_artifact_id'];
  for (const p of preds) {
    html = html.replace(new RegExp(`\\b${p}\\b`, 'g'), `<span class="ltl-field">${p}</span>`);
  }

  return html;
}

function renderPolicyDefinition(p) {
  let html = '<div class="pc-definition">';

  if (p.applies_when && Object.keys(p.applies_when).length) {
    html += `<div class="pc-def-section">
      <div class="pc-def-label">Scope</div>
      ${renderSelector(p.applies_when)}
    </div>`;
  }

  if (p.formula) {
    html += `<div class="pc-def-section">
      <div class="pc-def-label">Formula</div>
      <div class="pc-rule-block">${highlightLTL(p.formula)}</div>
    </div>`;
  }

  if (p.formal_src) {
    html += `<div class="pc-def-section">
      <div class="pc-def-label">IML Encoding</div>
      <div class="pc-rule-block clr-purple">${highlightIML(p.formal_src)}</div>
    </div>`;
  }

  html += '</div>';
  return html;
}

// ============================================================
// Policy Dashboard View
// ============================================================
function renderGradeView() {
  const el = document.getElementById('view-grade');
  if (!el) return;
  const g = window.__ponensGrade;
  if (!g) { el.innerHTML = '<div style="color:var(--text-secondary);padding:8px;">Grade is computed by the ponens CLI.</div>'; return; }
  const residuals = (traceData && traceData.residuals) || [];
  const sevColor = { critical: '#e5534b', high: '#e5534b', medium: '#e0a458', low: '#6ea8fe', info: 'var(--text-secondary)' };
  const gColor = g.overall >= 70 ? '#57ab5a' : g.overall >= 60 ? '#e0a458' : '#e5534b';
  // The Goals pane's shell, reused: one centered column, capped at a reading width, with each
  // block a card. The previous version hand-rolled a `max-width:1180px` div that never took effect
  // (see `.goals-view, .grade-view` in the CSS) and drew the axes as bare rows, so the pane looked
  // like a different product from the one next to it.
  let h = '<div class="grade-wrap">';
  h += '<div class="goal-block"><div class="goal-block-head">';
  h += '<div style="flex:none;width:86px;height:86px;border-radius:14px;border:1px solid var(--border);background:var(--bg-inset);display:flex;flex-direction:column;align-items:center;justify-content:center;">'
     + '<div style="font-size:38px;font-weight:800;line-height:1;color:' + gColor + ';">' + esc(g.grade) + '</div>'
     + '<div style="font-size:11.5px;color:var(--text-muted);margin-top:3px;">' + g.overall + '/100</div></div>';
  h += '<div class="goal-block-text"><div class="goal-block-intent">Trace grade</div>'
     + '<div class="goal-block-meta">' + (g.dimensions || []).length + ' axes, weighted - a score is a '
     + 'summary of the record, not a verdict on the code.</div></div>';
  h += '</div>';
  // The axes. A bar that runs the full width of the card is harder to compare than a short one, so
  // they share a fixed track and the numbers stay in a column the eye can run down.
  h += '<div style="display:flex;flex-direction:column;gap:11px;">';
  for (const d of (g.dimensions || [])) {
    const na = d.applicable === false, pct = Math.round((d.score || 0) * 100);
    const bar = na ? 'var(--text-muted)' : pct >= 70 ? '#57ab5a' : pct >= 40 ? '#e0a458' : '#e5534b';
    h += '<div style="display:flex;align-items:baseline;gap:12px;">'
       + '<div style="flex:0 0 150px;font-size:13px;font-weight:600;color:var(--text-bright);">' + esc(d.name) + '</div>'
       + '<div style="flex:0 0 180px;height:7px;background:var(--bg-inset);border-radius:4px;overflow:hidden;">'
       + '<div style="height:100%;width:' + (na ? 0 : pct) + '%;background:' + bar + ';"></div></div>'
       + '<div style="flex:0 0 42px;text-align:right;font-size:13px;font-weight:700;color:var(--text-bright);font-variant-numeric:tabular-nums;">' + (na ? 'n/a' : pct + '%') + '</div>'
       + '<div style="flex:0 0 34px;font-size:11px;color:var(--text-muted);">w' + d.weight + '</div>'
       + '<div style="flex:1;min-width:0;font-size:12px;color:var(--text-muted);">' + esc(d.note || '') + '</div>'
       + '</div>';
  }
  h += '</div></div>';
  h += '<div class="grade-sub">Gaps' + (residuals.length ? ' <span class="gh-count">' + residuals.length + '</span>' : '') + '</div>';
  if (!residuals.length) h += '<div class="goal-empty">No residuals declared - a trace with no declared gaps is suspicious, not clean.</div>';
  else h += _gapsBySeverity(residuals).map(_gapCard).join('');
  h += '</div>';
  el.innerHTML = h;
}

// Goals view (§18): declared intent + acceptance, with resolved status when the trace is enriched.
// `goalFaithfulnessV(g)` (GOAL_FAITHFULNESS_v0_1) is defined in viewer/core/faithfulness.mjs and
// INLINED here at build time (viewer/build.mjs), so the same source is import-tested for parity with
// the CLI's Python `faithfulness_of` (parity/check_faithfulness_parity.py). Do not redefine it here.

// A radial progress gauge (ported from the desktop's ProgressRing).
function _progressRing(pct) {
  const r = 21, c = 2 * Math.PI * r, off = c * (1 - pct / 100);
  return `<svg class="goal-ring" width="54" height="54" viewBox="0 0 54 54" aria-hidden="true">`
    + `<circle cx="27" cy="27" r="${r}" fill="none" stroke="var(--border)" stroke-width="5"/>`
    + `<circle cx="27" cy="27" r="${r}" fill="none" stroke="var(--accent)" stroke-width="5" stroke-linecap="round"`
    + ` stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${off.toFixed(1)}" transform="rotate(-90 27 27)"/>`
    + `<text x="27" y="31" text-anchor="middle" class="goal-ring-t">${pct}%</text></svg>`;
}

// "Needs your attention": blocked criteria + high-severity open residuals (issues), then medium/low
// residuals + unchecked criteria + uncovered intent clauses (recommendations). Ported from GoalHome.
function _goalAttentionHtml(g) {
  const norm = (s) => String(s || 'todo').toLowerCase().replace(/^accept/, '');
  const acc = g.acceptance || [];
  const f = goalFaithfulnessV(g);
  // WHICH gaps belong to THIS goal. `gap_residual_ids` is written by `ponens trace enrich`, and the
  // line above read every open residual in the trace regardless of `g` - so with two goals both
  // cards showed the same seven items, and a goal about refunds in billing.py was headed by seven
  // findings about `allowed_cents`. Repeating a list under each card does not read as "these are
  // trace-wide"; it reads as "these belong to this goal".
  //
  // The enrichment was already half-consumed here: `open_gaps`, the COUNT from the same pass, is
  // read a few lines up. The ids next to it were not.
  const allOpen = (traceData?.residuals || []).filter((r) => !r.status || r.status === 'open');
  const rids = Array.isArray(g.gap_residual_ids) ? new Set(g.gap_residual_ids.map(String)) : null;
  // Unattributed and more than one goal: say nothing here rather than something false. The goals
  // view puts those gaps under their own heading instead (see `_unattributedGapsHtml`).
  const residuals = rids ? allOpen.filter((r) => rids.has(String(r.residual_id)))
    : ((traceData?.goals || []).length > 1 ? [] : allOpen);
  const labelOf = (a) => a.statement || a.label || (a.component && (a.component.function || a.component.symbol)) || a.id;
  const attn = [];
  for (const it of acc) if (norm(it.status) === 'blocked') {
    const ev = it.evidence_ref || (typeof it.evidence === 'string' ? it.evidence : null);
    attn.push({ tone: 'issue', glyph: '⚠', text: `Issue: ${labelOf(it)}`, ev });
  }
  // `summary` first, then `statement`: the same order the gap cards use. Leading with
  // `suggested_check` put the ADVICE in the headline, and advice is generic - three different
  // bounded goals all rendered as the identical row "Recommended: prove the property unbounded, or
  // accept the bound as the scope of the claim", which tells a reader nothing about which three.
  const _attnText = (r) => r.summary || r.statement || r.suggested_check || r.kind || 'open item';
  for (const r of residuals) { const s = (r.severity || '').toLowerCase(); if (['critical', 'high', 'error'].includes(s)) attn.push({ tone: 'issue', glyph: '⚠', text: _attnText(r), rid: r.residual_id }); }
  for (const r of residuals) { const s = (r.severity || '').toLowerCase(); if (['critical', 'high', 'error'].includes(s)) continue; attn.push({ tone: 'rec', glyph: '○', text: 'Recommended: ' + _attnText(r), rid: r.residual_id }); }
  for (const it of acc) if (norm(it.status) === 'todo') attn.push({ tone: 'rec', glyph: '○', text: 'Recommended: verify ' + labelOf(it) });
  for (const c of (f.uncovered || [])) attn.push({ tone: 'issue', glyph: '⚠', text: `Intent not covered by any requirement: "${c}"` });
  if (!attn.length) return '';
  // Every row is rendered; the ones past the fifth start collapsed. They used to be sliced away
  // entirely behind a "+N more" that carried `cursor:pointer` and an accent colour but no handler -
  // an affordance that looked live and did nothing, on the one list whose whole job is to tell a
  // reader what still needs doing.
  const CUT = 5;
  const rows = attn.map((a, i) => {
    const click = a.ev ? `onclick="switchView('dag');selectDAGNode('${esc(a.ev)}')"` : a.rid ? `onclick="openModal('residuals')"` : '';
    return `<li class="gh-attn-item tone-${a.tone}${(a.ev || a.rid) ? ' clickable' : ''}"${i >= CUT ? ' hidden' : ''} ${click}><span class="gh-attn-glyph">${a.glyph}</span><span class="gh-attn-text">${esc(a.text)}</span></li>`;
  }).join('');
  const more = attn.length > CUT
    ? `<li><button type="button" class="gh-attn-more" aria-expanded="false" onclick="toggleGoalAttention(this)">+${attn.length - CUT} more</button></li>`
    : '';
  return `<div class="gh-attn-title">Needs your attention <span class="gh-count">${attn.length}</span></div><ul class="gh-attn">${rows}${more}</ul>`;
}

// Goal graph (ported from GoalGraph.tsx): a shallow goal → criteria → evidence/residual DAG. Nodes are
// absolutely-positioned; edges drawn in an SVG layer. Evidence opens in the Artifacts view.
function renderGoalGraphHtml(g) {
  const norm = (s) => String(s || 'todo').toLowerCase().replace(/^accept/, '');
  const acc = g.acceptance || [];
  if (!acc.length) return '<div class="gg-empty">No acceptance criteria to graph.</div>';
  const artById = new Map((traceData?.artifacts || []).map((a) => [a.artifact_id, a]));
  const resById = new Map((traceData?.residuals || []).map((r) => [r.residual_id, r]));
  const EV_LABEL = { VerificationResult: 'Verified', VerificationGoal: 'Goal', IMLModel: 'Formal Model', SourceCode: 'Source', Diff: 'Edit', GeneratedTests: 'Tests', Tests: 'Tests', StateSpaceAnalysisResult: 'Regions', Decomposition: 'Regions', Decomp: 'Regions', ConformanceResult: 'Fidelity', CommandResult: 'Command', AnalysisNote: 'Note', Commit: 'Commit' };
  const evColor = (t) => dagTypeColor(t).border;
  const clip = (s, n = 40) => (s && s.length > n ? s.slice(0, n - 1) + '…' : (s || ''));
  const nodes = acc.map((it) => {
    const status = norm(it.status);
    const evId = it.evidence_ref || (typeof it.evidence === 'string' ? it.evidence : null);
    const b = it.binding || {};
    const rid = b.residual_id || b.residualId || null;
    const kind = it.kind || (it.evidence && typeof it.evidence === 'object' && (it.evidence.artifact || it.evidence.artifact_type)) || 'criterion';
    const label = it.statement || it.label || (it.component && (it.component.function || it.component.symbol)) || it.id;
    return { id: it.id, kind, label, status, ev: evId ? artById.get(evId) : null, residual: rid ? resById.get(rid) : null };
  });
  const PAD = 10, GOAL_W = 190, GOAL_H = 84, CRIT_W = 230, NODE_H = 48, ROW_GAP = 14, EV_W = 182, COL_GAP = 40;
  const critX = PAD + GOAL_W + COL_GAP, evX = critX + CRIT_W + COL_GAP;
  const height = PAD * 2 + nodes.length * NODE_H + (nodes.length - 1) * ROW_GAP;
  const width = evX + EV_W + PAD;
  const critTop = (i) => PAD + i * (NODE_H + ROW_GAP);
  const critCY = (i) => critTop(i) + NODE_H / 2;
  const goalCY = height / 2;
  const edge = (x1, y1, x2, y2) => { const mx = (x1 + x2) / 2; return `M ${x1} ${y1} C ${mx} ${y1}, ${mx} ${y2}, ${x2} ${y2}`; };
  let edges = '';
  nodes.forEach((n, i) => {
    const done = n.status === 'done', blocked = n.status === 'blocked' || (n.residual && n.residual.status !== 'addressed');
    const cls = 'gg-edge' + (done ? ' done' : blocked ? ' blocked' : '');
    edges += `<path class="${cls}" d="${edge(PAD + GOAL_W, goalCY, critX, critCY(i))}"/>`;
    if (n.ev || n.residual) edges += `<path class="${cls}" d="${edge(critX + CRIT_W, critCY(i), evX, critCY(i))}"/>`;
  });
  let h = `<div class="gg" style="width:${width}px;height:${height}px;">`;
  h += `<svg class="gg-edges" width="${width}" height="${height}">${edges}</svg>`;
  h += `<div class="gg-node gg-goal" style="left:${PAD}px;top:${goalCY - GOAL_H / 2}px;width:${GOAL_W}px;height:${GOAL_H}px;"><div class="gg-goal-pct">${Math.round((g.progress || 0) * 100)}%</div><div class="gg-goal-intent" title="${esc(g.intent || '')}">${esc(clip(g.intent || '(goal)', 62))}</div></div>`;
  nodes.forEach((n, i) => {
    h += `<div class="gg-node gg-crit st-${n.status}" style="left:${critX}px;top:${critTop(i)}px;width:${CRIT_W}px;height:${NODE_H}px;"><span class="gi-kind">${esc(n.kind)}</span><span class="gg-crit-label" title="${esc(n.label)}">${esc(clip(n.label))}</span></div>`;
    if (n.ev) {
      const col = evColor(n.ev.artifact_type);
      h += `<div class="gg-node gg-ev" style="left:${evX}px;top:${critTop(i)}px;width:${EV_W}px;height:${NODE_H}px;border-left-color:${col};" onclick="switchView('dag');selectDAGNode('${esc(n.ev.artifact_id)}')" title="Open ${esc(n.ev.name || n.ev.artifact_id)} in Artifacts"><span class="gg-ev-dot" style="background:${col}"></span><span class="gg-ev-body"><span class="gg-ev-type">${esc(EV_LABEL[n.ev.artifact_type] || n.ev.artifact_type)}</span><span class="gg-ev-name">${esc(clip(n.ev.name || n.ev.artifact_id, 26))}</span></span></div>`;
    } else if (n.residual) {
      h += `<div class="gg-node gg-ev gg-gap" style="left:${evX}px;top:${critTop(i)}px;width:${EV_W}px;height:${NODE_H}px;" onclick="openModal('residuals')" title="${esc(n.residual.statement || 'open gap')}"><span class="gg-ev-dot gg-gap-dot"></span><span class="gg-ev-body"><span class="gg-ev-type">gap${n.residual.severity ? ' · ' + esc(n.residual.severity) : ''}</span><span class="gg-ev-name">${esc(clip(n.residual.kind || 'open', 26))}</span></span></div>`;
    } else if (n.status !== 'done') {
      h += `<div class="gg-node gg-ev gg-pending" style="left:${evX}px;top:${critTop(i)}px;width:${EV_W}px;height:${NODE_H}px;"><span class="gg-ev-dot gg-pending-dot"></span><span class="gg-ev-body"><span class="gg-ev-type">no evidence yet</span></span></div>`;
    }
  });
  h += `</div>`;
  return h;
}

function renderGoalsView() {
  const el = document.getElementById('view-goals');
  const goals = traceData?.goals || [];
  if (!goals.length) {
    el.innerHTML = '<p style="color:var(--text-muted);padding:32px;">No goals declared in this trace.</p>';
    return;
  }
  const norm = (s) => String(s || 'todo').toLowerCase().replace(/^accept/, '');
  const glyph = { done: '\u2713', doing: '\u25D0', blocked: '\u2717', todo: '\u25CB', unresolved: '?' };
  // Has the resolver run over this goal? Resolved status is `ponens trace enrich`'s projection, never
  // authored - so a goal with criteria but no resolution is UNKNOWN, not unmet. Rendering it as `todo`
  // made an enrichment that never ran look exactly like work that was checked and found wanting: a
  // false negative on the one pane a reviewer reads, and silent. `progress` is the reliable signal -
  // enrich always writes it, authoring never does.
  const resolved = (g) => g.progress != null
    || (g.acceptance || []).some((a) => a.status != null && a.status !== '');
  let html = '<div class="goals-wrap">';
  // With one goal the card IS the page and a header would be noise. With several, a reader needs to
  // know that up front - the cards stack, so the second one is below the fold and nothing on screen
  // said it was there.
  if (goals.length > 1) {
    const met = goals.filter((x) => (x.progress != null ? x.progress : 0) >= 1).length;
    html += `<div class="goals-count">${goals.length} goals<span>${met} met</span></div>`;
  }
  for (const g of goals) {
    const acc = g.acceptance || [];
    const doneN = acc.filter((a) => norm(a.status) === 'done').length;
    const prog = (g.progress != null) ? g.progress : (acc.length ? doneN / acc.length : 0);
    const pct = Math.round(prog * 100);
    const gaps = g.open_gaps || 0;
    const coneN = Array.isArray(g.cone) ? g.cone.length : null;
    const f = goalFaithfulnessV(g);
    const isResolved = resolved(g);
    const accHtml = acc.map((a) => {
      // `unresolved` is not a status a producer writes - it is the ABSENCE of one, said out loud.
      const st = isResolved ? norm(a.status) : 'unresolved';
      // Typed Goal-Contract criterion: component + evidence:{artifact}. Legacy: kind + label + evidence(id).
      const comp = a.component && (a.component.function || a.component.function_ || a.component.symbol);
      const artType = a.evidence && typeof a.evidence === 'object' && (a.evidence.artifact || a.evidence.artifact_type || a.evidence.type);
      const kind = a.kind || artType || 'criterion';
      const label = a.statement || a.label || (comp ? `${comp}` : '');
      // The resolved evidence pointer is a STRING (legacy `evidence`, or typed `evidence_ref`); never the spec object.
      const evRef = a.evidence_ref || (typeof a.evidence === 'string' ? a.evidence : null);
      return `<li class="goal-acc-item ga-${st}">`
        + `<span class="goal-acc-glyph">${glyph[st] || '○'}</span>`
        + `<span class="goal-acc-kind gk-${esc(kind)}">${esc(kind)}</span>`
        + `<span class="goal-acc-label">${esc(label)}</span>`
        + (a.author ? `<span class="goal-acc-author" title="Authored by the ${esc(a.author)}">${esc(a.author)}</span>` : '')
        + (evRef ? `<span class="goal-acc-ev goal-acc-ev-link" title="Open the evidence (${esc(evRef)})" onclick="event.stopPropagation();openGoalEvidence('${esc(evRef)}')">${esc(evRef)}</span>` : '')
        + `</li>`;
    }).join('');
    // The "met vs certified" pair — two orthogonal axes. Met = criteria resolved from evidence;
    // certified = a reviewer confirmed those were the RIGHT criteria (a different principal).
    const metBadge = `<span class="gf-badge ${f.met ? 'gf-ok' : 'gf-pend'}" title="All required acceptance criteria resolved from the trace's own evidence.">${f.met ? '✓' : '○'} ${f.met ? 'Met' : 'Not yet met'}</span>`;
    // Governed = the goal's own policies held over its cone (Goal Contract). Only shown when the goal
    // declares policies (enrich sets g.governed to true/false; absent means none declared).
    const govFail = (g.governance || []).filter((e) => e.status === 'failed').map((e) => e.name || e.policy_id);
    const govBadge = (g.governed === true)
      ? `<span class="gf-badge gf-ok" title="The policies this goal is subject to held over its relevance cone.">✓ Governed</span>`
      : (g.governed === false)
        ? `<span class="gf-badge gf-fail" title="A policy the goal is subject to failed: ${esc(govFail.join(', ') || 'see the Policies tab')}.">✗ Not governed</span>`
        : '';
    const certBadge = f.certified
      ? `<span class="gf-badge gf-cert" title="A reviewer (${esc(String(f.reviewer))}) confirmed the definition of done faithfully captures the intent.">✓ Certified · reviewed by ${esc(String(f.reviewer))}</span>`
      : (f.met ? `<span class="gf-badge gf-warn" title="Requirements are met, but the same party that met the goal also defined it. A non-doer should confirm the criteria are the right ones.">○ Not certified — self-authored bar</span>` : '');
    const seam = f.intentAuthor
      ? `<span class="gf-seam" title="The seam: the intent is the user's; the acceptance criteria are the agent's formalization of it.">intent: ${esc(String(f.intentAuthor))} → criteria: agent</span>`
      : '';
    const warns = [];
    for (const c of f.uncovered) warns.push(`<div class="gf-warn-row">⚠ Intent not covered by any requirement: “${esc(c)}”.</div>`);
    const faithHtml = `<div class="goal-faith">${metBadge}${govBadge}${certBadge}${seam}</div>${warns.join('')}`;
    html += `<div class="goal-block">`
      + `<div class="goal-block-head">`
      + _progressRing(pct)
      + `<div class="goal-block-text">`
      + `<div class="goal-block-intent">${esc(g.intent || '(untitled goal)')}</div>`
      + `<div class="goal-block-meta">${doneN}/${acc.length} done`
      + (gaps ? ` · <span class="goal-gaps-n">${gaps} open ${gaps === 1 ? 'gap' : 'gaps'}</span>` : '')
      + (coneN != null ? ` · ${coneN} steps` : '')
      + `</div>`
      + ((g.scope || []).length ? `<div class="goal-scopes">${g.scope.map((s) => `<span class="goal-scope-chip">${esc(s)}</span>`).join('')}</div>` : '')
      + `</div></div>`
      + faithHtml
      + _goalAttentionHtml(g)
      + `<div class="goal-section-t">What must be true</div>`
      // Say it once, above the list, rather than leaving a reader to wonder why every line is a `?`.
      + (acc.length && !isResolved
        ? `<div class="goal-empty">Not yet checked against the record - these are the criteria as `
          + `authored, with no verdict resolved against them. Run <code>ponens trace enrich</code>. `
          + `Until then <b>unresolved is not unmet</b>: the work may well be done.</div>`
        : '')
      // An empty `<ul>` under a heading reads as a rendering failure. It is not: it means nobody
      // stated what would settle this goal, which is the more important thing to say - a goal with
      // no criteria cannot be met, and its 0% is a measure of nothing rather than of no progress.
      + (acc.length
        ? `<ul class="goal-acc">${accHtml}</ul>`
        : `<div class="goal-empty">No criteria yet - nothing here states what would settle this `
          + `goal, so it cannot be met and the ${pct}% above measures nothing. Add what must be `
          + `true of the code for this to count as done.</div>`)
      + (acc.length ? `<details class="goal-graph-wrap"><summary>How this was checked — goal graph</summary>${renderGoalGraphHtml(g)}</details>` : '')
      + `</div>`;
  }
  html += _unattributedGapsHtml(goals);
  html += '</div>';
  el.innerHTML = html;
}

// Open gaps that no goal claims. Only reachable when a trace has SEVERAL goals and has not been
// enriched with `gap_residual_ids` - the per-goal cards then say nothing about them, so without this
// they would vanish from the Goals view entirely. Unattributed is a fact about the record worth
// showing, and it is not the same fact as "this goal has these gaps".
function _unattributedGapsHtml(goals) {
  if (goals.length < 2) return '';
  if (goals.some((g) => Array.isArray(g.gap_residual_ids))) return '';
  const open = (traceData?.residuals || []).filter((r) => !r.status || r.status === 'open');
  if (!open.length) return '';
  const rows = open.slice(0, 6).map((r) =>
    `<li class="gh-attn-item tone-rec"><span class="gh-attn-glyph">\u25CB</span>`
    + `<span class="gh-attn-text">${esc(r.summary || r.statement || r.kind || 'open item')}</span></li>`).join('');
  const more = open.length > 6 ? `<li class="gh-attn-more" style="cursor:default;">+${open.length - 6} more in Gaps</li>` : '';
  return `<div class="goal-block"><div class="gh-attn-title">Open gaps not attributed to a goal `
    + `<span class="gh-count">${open.length}</span></div>`
    + `<div class="goal-block-meta" style="margin:0 0 8px;">This trace has not been enriched, so the `
    + `record does not say which goal these belong to. Run <code>ponens trace enrich</code> to attribute them.</div>`
    + `<ul class="gh-attn">${rows}${more}</ul></div>`;
}

// Reveal the attention rows past the fifth, and fold them back. A button, not a styled <li>: it is
// a control, so it should be reachable by keyboard and announce its state.
function toggleGoalAttention(btn) {
  const ul = btn.closest('ul');
  if (!ul) return;
  const extra = ul.querySelectorAll('.gh-attn-item[hidden], .gh-attn-item[data-folded]');
  const open = btn.getAttribute('aria-expanded') === 'true';
  for (const li of extra) {
    if (open) { li.hidden = true; li.removeAttribute('data-folded'); }
    else { li.hidden = false; li.setAttribute('data-folded', '1'); }
  }
  btn.setAttribute('aria-expanded', open ? 'false' : 'true');
  btn.textContent = open ? `+${extra.length} more` : 'Show less';
}
window.toggleGoalAttention = toggleGoalAttention;

// "2026-09-25T13:13:00.527Z" reads like a machine field. The seconds and milliseconds are noise for
// "when was this run", and the `T`/`Z` are the part a person has to decode.
//
// Trimmed IN PLACE rather than converted to local time. Converting is friendlier for "was this
// recent", but it silently changes the number: a trace stamped 13:13Z would head the page as 08:13
// for a reader in Chicago, and the first thing anyone does with a disputed record is compare the
// header against the file. A timestamp is evidence, so it keeps its own zone and says which.
//
// The full instant stays on the `title` - the display may round, the record may not.
function _fmtStamp(ts) {
  if (!ts) return '';
  const m = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?\s*(Z|[+-]\d{2}:?\d{2})?$/.exec(String(ts).trim());
  if (!m) return String(ts);               // a shape we do not recognise - show it unchanged
  const zone = m[3] === 'Z' ? ' UTC' : m[3] ? ' ' + m[3] : '';
  return `${m[1]} ${m[2]}${zone}`;
}
window._fmtStamp = _fmtStamp;

// Expand + scroll to a specific policy card in the policy dashboard (host embedding: select()).
function selectPolicy(policyId) {
  const card = document.querySelector(`.policy-card[data-policy-id="${policyId}"]`);
  if (!card) return;
  card.classList.add('expanded', 'highlight');
  card.scrollIntoView({ behavior: 'smooth', block: 'center' });
  setTimeout(() => card.classList.remove('highlight'), 1500);
}

// Navigate from a policy citation to the actual object: the action (Flow) or artifact (Artifacts DAG).
// In a host embedding (desktop) a single pane is pinned to the policy view, so defer to the host hook
// __ponensNavigate to open the right sibling pane; standalone we switch view + select in place.
function policyGoto(kind, id) {
  if (typeof window.__ponensNavigate === 'function') { window.__ponensNavigate(kind, id); return; }
  if (kind === 'action') { switchView('flow'); selectAction(id); }
  else { switchView('dag'); selectDAGNode(id); }
}

// A clickable action citation (#7) in a policy card.
function _pcActionLink(id) {
  return `<span class="pc-link" onclick="event.stopPropagation();policyGoto('action',${JSON.stringify(id)})">#${esc(String(id))}</span>`;
}

// Readable, clickable label for an artifact/residual id cited by a policy evaluation — its name (id as
// tooltip) so a violation reads "Violates: tests" and clicking it jumps to that node.
function _pcArtLabel(id) {
  const a = traceData?._artifactMap?.[id];
  const name = a && (a.name || (a.payload && a.payload.statement));
  const text = name ? esc(name) : esc(id);
  return `<span class="pc-link" title="${esc(id)}" onclick="event.stopPropagation();policyGoto('artifact',${JSON.stringify(id)})">${text}</span>`;
}

// Friendly label + explanatory tooltip for a policy's scope (what it quantifies over) and kind (the
// category of obligation). The tooltip names THIS value AND enumerates the other possibilities, so a
// reader learns the whole vocabulary on hover. Matched by value with underscores stripped, so both
// the snake-case (`trace_invariant`) and schema CamelCase (`TraceInvariant`/`TraceScope`) forms resolve.
const _SCOPE_DEFS = [
  { keys: ['trace', 'tracescope'], label: 'Whole trace', desc: 'holds across the entire run (session)' },
  { keys: ['action', 'actionscope'], label: 'Per-action', desc: 'checked at each matching step' },
  { keys: ['artifact', 'artifactscope'], label: 'Per-artifact', desc: 'about individual artifacts (models, results, tests, diffs…)' },
  { keys: ['module', 'modulescope'], label: 'Per-module', desc: 'about a code module / high-stakes path (e.g. payments)' },
];
const _KIND_DEFS = [
  { keys: ['traceinvariant'], label: 'Invariant', desc: 'must always hold' },
  { keys: ['approvalrequirement'], label: 'Approval', desc: 'requires explicit sign-off' },
  { keys: ['reasoningrequirement'], label: 'Reasoning', desc: 'requires formal reasoning before an action' },
  { keys: ['lineagerequirement'], label: 'Lineage', desc: 'requires specific provenance in an artifact’s lineage' },
  { keys: ['referenceintegrity'], label: 'References', desc: 'requires references to resolve to real artifacts' },
  { keys: ['conformancerequirement'], label: 'Conformance', desc: 'requires the model to match the code (fidelity)' },
  { keys: ['structural'], label: 'Structural', desc: 'checked by a structural evaluator, not a temporal formula' },
];
function _policyMeta(defs, val, noun) {
  const norm = String(val || '').toLowerCase().replace(/_/g, '');
  const cur = defs.find((d) => d.keys.includes(norm));
  const label = cur ? cur.label : (val || '—');
  const head = cur
    ? `<b>${esc(cur.label)}</b> — ${esc(cur.desc)}`
    : `<b>${esc(val || 'unknown')}</b>`;
  const others = defs.filter((d) => d !== cur)
    .map((d) => `<span class="pc-tip-li"><b>${esc(d.label)}</b> — ${esc(d.desc)}</span>`).join('');
  // A block of inline spans (valid inside the chip's <span>); styled as a bulleted list by CSS.
  const tipHtml = `<span class="pc-tip-noun">${esc(noun)}</span>`
    + `<span class="pc-tip-head">${head}</span>`
    + `<span class="pc-tip-sub">Other ${esc(noun.toLowerCase())}s</span>`
    + others;
  return { label, tipHtml };
}
function _policyScope(s) { return _policyMeta(_SCOPE_DEFS, s, 'Scope'); }
function _policyKind(k) { return _policyMeta(_KIND_DEFS, k, 'Kind'); }

function renderPolicyView() {
  const el = document.getElementById('view-policy');
  const policies = traceData?.policies || [];
  const evals = traceData?.policy_evaluations || [];
  const props = traceData?.process_properties || [];

  // If no policies (v1.0), fall back to process_properties display
  if (!policies.length && !props.length) {
    el.innerHTML = '<p style="color:#64748b;padding:32px;">No policies or process properties in this trace.</p>';
    return;
  }

  // v1.0 fallback: render process_properties as a simple dashboard
  if (!policies.length && props.length) {
    const passed = props.filter(p => p.passed).length;
    const failed = props.length - passed;
    let html = `<h2 style="font-size:14px;font-weight:600;color:#64748b;text-transform:uppercase;letter-spacing:0.06em;margin-bottom:20px;">Process Properties</h2>`;
    html += `<div class="policy-summary-bar">
      <div class="policy-stat"><div class="ps-num" style="color:#f1f5f9;">${props.length}</div><div class="ps-label">Total</div></div>
      <div class="policy-stat"><div class="ps-num clr-green">${passed}</div><div class="ps-label">Passed</div></div>
      <div class="policy-stat"><div class="ps-num" style="color:${failed ? '#fca5a5' : '#64748b'};">${failed}</div><div class="ps-label">Failed</div></div>
    </div>`;
    for (const p of props) {
      html += `<div class="policy-card">
        <div class="pc-icon">${p.passed ? '\u2705' : '\u274C'}</div>
        <div class="pc-body">
          <div class="pc-name">${esc(p.name)}</div>
          <div class="pc-desc">${esc(PROP_DESCRIPTIONS[p.name] || '')}</div>
        </div>
        <span class="pc-status-badge ${p.passed ? 'passed' : 'failed'}">${p.passed ? 'passed' : 'failed'}</span>
      </div>`;
    }
    el.innerHTML = html;
    return;
  }

  // v1.1: full policy dashboard
  const evalMap = {};
  for (const e of evals) evalMap[e.policy_id] = e;

  // Count each policy's EFFECTIVE status (a policy with no evaluation is 'unknown', same as its
  // card) so the tallies match the cards and sum to policies.length — otherwise un-evaluated
  // policies show "UNKNOWN" per-card while the dashboard reads 0/0/0/0.
  const effStatus = (p) => evalMap[p.policy_id]?.status || 'unknown';
  const passed = policies.filter(p => effStatus(p) === 'passed').length;
  const failed = policies.filter(p => effStatus(p) === 'failed').length;
  const na = policies.filter(p => effStatus(p) === 'not_applicable').length;
  const unk = policies.filter(p => effStatus(p) === 'unknown').length;

  let html = `<h2 style="font-size:14px;font-weight:600;color:#64748b;text-transform:uppercase;letter-spacing:0.06em;margin-bottom:20px;">Policy Compliance Dashboard</h2>`;

  // Summary stats
  html += `<div class="policy-summary-bar">
    <div class="policy-stat"><div class="ps-num" style="color:var(--text-primary);">${policies.length}</div><div class="ps-label">Policies</div></div>
    <div class="policy-stat"><div class="ps-num clr-green">${passed}</div><div class="ps-label">Passed</div></div>
    <div class="policy-stat"><div class="ps-num" style="color:${failed ? 'var(--red)' : 'var(--text-dim)'};">${failed}</div><div class="ps-label">Failed</div></div>
    <div class="policy-stat"><div class="ps-num" style="color:var(--text-muted);">${na}</div><div class="ps-label">Not Applicable</div></div>
    ${unk ? `<div class="policy-stat"><div class="ps-num clr-yellow">${unk}</div><div class="ps-label">Unknown</div></div>` : ''}
  </div>`;

  // Group by severity
  const severityOrder = ['error', 'warning', 'info'];
  const severityColors = { error: '#ef4444', warning: '#f59e0b', info: '#3b82f6' };
  const severityIcons = { error: '\u{1F6E1}\uFE0F', warning: '\u{26A0}\uFE0F', info: '\u{2139}\uFE0F' };
  const severityLabels = { error: 'Critical', warning: 'Moderate', info: 'Informational' };

  for (const sev of severityOrder) {
    const group = policies.filter(p => p.severity === sev);
    if (!group.length) continue;

    html += `<div class="policy-group">
      <div class="policy-group-header">
        ${severityIcons[sev]} ${severityLabels[sev].toUpperCase()} <span style="color:#475569;font-weight:400;">(${group.length})</span>
      </div>`;

    for (const p of group) {
      const ev = evalMap[p.policy_id];
      const status = ev?.status || 'unknown';
      const statusIcon = status === 'passed' ? '\u2705' : status === 'failed' ? '\u274C' : status === 'not_applicable' ? '\u2796' : '\u2753';
      const hasDef = p.applies_when || p.formula || p.formal_src;

      html += `<div class="policy-card expanded" data-policy-id="${esc(p.policy_id)}">
        <div class="pc-icon">${statusIcon}</div>
        <div class="pc-body">
          <div class="pc-name">${esc(p.name)}</div>
          ${p.description ? `<div class="pc-desc">${esc(p.description)}</div>` : ''}
          <div class="pc-meta">
            ${p.scope ? (m => `<span class="pc-meta-item"><span class="pc-meta-label">Scope</span><span class="pc-tag scope">${esc(m.label)}<span class="pc-tip">${m.tipHtml}</span></span></span>`)(_policyScope(p.scope)) : ''}
            ${p.kind ? (m => `<span class="pc-meta-item"><span class="pc-meta-label">Kind</span><span class="pc-tag kind">${esc(m.label)}<span class="pc-tip">${m.tipHtml}</span></span></span>`)(_policyKind(p.kind)) : ''}
          </div>
          ${ev?.note ? `<div class="pc-note">${esc(ev.note)}</div>` : ''}
          ${ev?.evidence_action_ids?.length ? `<div class="pc-evidence">Evidence: actions ${ev.evidence_action_ids.map(_pcActionLink).join(', ')}</div>` : ''}
          ${ev?.evidence_artifact_ids?.length ? `<div class="pc-evidence">Evidence: ${ev.evidence_artifact_ids.map(_pcArtLabel).join(', ')}</div>` : ''}
          ${ev?.violating_action_ids?.length ? `<div class="pc-evidence clr-red">Violations: actions ${ev.violating_action_ids.map(_pcActionLink).join(', ')}</div>` : ''}
          ${ev?.violating_artifact_ids?.length ? `<div class="pc-evidence clr-red">Violates: ${ev.violating_artifact_ids.map(_pcArtLabel).join(', ')}</div>` : ''}
          ${hasDef ? renderPolicyDefinition(p) : ''}
        </div>
        <span class="pc-status-badge ${status.replace(/ /g,'_')}">${esc(status)}</span>
      </div>`;
    }
    html += `</div>`;
  }

  el.innerHTML = html;
}

// ============================================================
// PDF Report Generation
// ============================================================
function generateReport() {
  if (!traceData) {
    alert('No trace loaded.');
    return;
  }

  const d = traceData;
  const actions = d.actions || [];
  const artifacts = d.artifacts || [];
  const policies = d.policies || [];
  const evals = d.policy_evaluations || [];
  const props = d.process_properties || [];

  // Collect reasoning stats
  const formalizations = actions.filter(a => a.formalization);
  const vgDefs = actions.filter(a => a.vg_defined);
  const verifications = actions.filter(a => a.vg_result);
  const decompositions = actions.filter(a => a.decomposition);
  const testGens = actions.filter(a => a.generated_tests);
  const proved = verifications.filter(a => a.vg_result?.status === 'proved');
  const refuted = verifications.filter(a => a.vg_result?.status === 'refuted');
  const sat = verifications.filter(a => a.vg_result?.status === 'sat');
  const totalTests = testGens.reduce((s, a) => s + (a.generated_tests?.tests?.length || 0), 0);
  const totalRegions = decompositions.reduce((s, a) => s + (a.decomposition?.regions?.length || 0), 0);

  let totalPropsProved = 0;
  for (const a of proved) {
    const ps = a.vg_result?.result?.proved?.properties;
    totalPropsProved += ps ? ps.filter(p => p.status === 'proved').length : 1;
  }

  // Policy stats
  const evalMap = {};
  for (const e of evals) evalMap[e.policy_id] = e;
  const polPassed = evals.filter(e => e.status === 'passed').length;
  const polFailed = evals.filter(e => e.status === 'failed').length;
  const polNA = evals.filter(e => e.status === 'not_applicable').length;

  // Execution timing
  const reasoningActions = actions.filter(a => a.category === 'reasoning' && a.execution?.duration_ms);
  const totalMs = reasoningActions.reduce((s, a) => s + a.execution.duration_ms, 0);

  // Build report HTML
  const now = new Date().toISOString().split('T')[0];

  let html = `<!DOCTYPE html>
<html>
<head>
<meta charset="UTF-8">
<title>Ponens Trace Report</title>
<style>
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    color: #0c2340; background: #fff; padding: 40px 50px; font-size: 11px; line-height: 1.5;
  }
  @page { margin: 30px 40px; size: A4; }

  .report-header {
    display: flex; align-items: flex-start; justify-content: space-between;
    border-bottom: 3px solid #0088b8; padding-bottom: 16px; margin-bottom: 24px;
  }
  .report-header h1 { font-size: 20px; color: #0c2340; font-weight: 700; }
  .report-header .subtitle { font-size: 11px; color: #3d5670; margin-top: 4px; }
  .report-header .meta { text-align: right; font-size: 10px; color: #6a7a8c; }
  .report-header .meta div { margin-bottom: 2px; }

  h2 {
    font-size: 14px; font-weight: 700; color: #0c2340;
    border-bottom: 1px solid #cdd2dc; padding-bottom: 4px; margin: 20px 0 10px 0;
  }
  h3 { font-size: 12px; font-weight: 600; color: #1e3a56; margin: 12px 0 6px 0; }

  .stats-grid {
    display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-bottom: 16px;
  }
  .stat-box {
    border: 1px solid #cdd2dc; border-radius: 6px; padding: 10px 14px; text-align: center;
  }
  .stat-box .num { font-size: 22px; font-weight: 700; }
  .stat-box .label { font-size: 9px; color: #6a7a8c; text-transform: uppercase; letter-spacing: 0.04em; margin-top: 2px; }
  .stat-green { color: #0a7a4a; }
  .stat-red { color: #b82030; }
  .stat-blue { color: #0088b8; }
  .stat-gray { color: #6a7a8c; }

  table { width: 100%; border-collapse: collapse; margin: 8px 0 16px 0; font-size: 10px; }
  th {
    text-align: left; padding: 6px 8px; background: #eef1f5; color: #3d5670;
    font-size: 9px; text-transform: uppercase; letter-spacing: 0.04em; border-bottom: 1px solid #cdd2dc;
  }
  td { padding: 5px 8px; border-bottom: 1px solid #eef1f5; vertical-align: top; }
  tr:hover { background: #f8f9fb; }

  .badge {
    display: inline-block; font-size: 8px; font-weight: 700; padding: 1px 6px;
    border-radius: 3px; text-transform: uppercase;
  }
  .badge-proved { background: #e6f5ee; color: #085a38; }
  .badge-refuted { background: #fde8ea; color: #8a1520; }
  .badge-sat { background: #e6f0fa; color: #084880; }
  .badge-pending { background: #faf3dc; color: #5a4508; }
  .badge-passed { background: #e6f5ee; color: #085a38; }
  .badge-failed { background: #fde8ea; color: #8a1520; }
  .badge-na { background: #eef1f5; color: #6a7a8c; }
  .badge-unknown { background: #faf3dc; color: #5a4508; }
  .badge-error { background: #fde8ea; color: #8a1520; }
  .badge-warning { background: #faf3dc; color: #5a4508; }
  .badge-info { background: #e6f0fa; color: #084880; }
  .badge-transparent { background: #e6f5ee; color: #085a38; }

  .code {
    font-family: 'SF Mono', 'Fira Code', monospace; font-size: 10px;
    background: #f4f6f9; border: 1px solid #e4e8ee; border-radius: 4px;
    padding: 6px 8px; white-space: pre-wrap; margin: 4px 0;
  }

  .action-row td:first-child { font-weight: 600; white-space: nowrap; }
  .section { page-break-inside: avoid; }
  .page-break { page-break-before: always; }

  .footer {
    margin-top: 30px; padding-top: 10px; border-top: 1px solid #cdd2dc;
    font-size: 9px; color: #6a7a8c; display: flex; justify-content: space-between;
  }
</style>
</head>
<body>

<div class="report-header">
  <div style="display:flex;align-items:flex-start;gap:12px;">
    <svg width="32" height="32" viewBox="0 0 24 24" style="flex:none;display:block;margin-top:2px;" aria-hidden="true"><defs><linearGradient id="pvm2" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#6ea8fe"/><stop offset="1" stop-color="#9d7bff"/></linearGradient></defs><circle cx="12" cy="6" r="3" fill="url(#pvm2)"/><circle cx="6" cy="17.5" r="3" fill="url(#pvm2)"/><circle cx="18" cy="17.5" r="3" fill="url(#pvm2)"/></svg>
    <div>
      <h1>Ponens Trace Report</h1>
      <div class="subtitle"><strong>Objective:</strong> ${esc(d.trigger?.description || 'Agent trace report')}</div>
    </div>
  </div>
  <div class="meta">
    <div><strong>Trace ID:</strong> ${esc(d.trace_id || 'N/A')}</div>
    <div><strong>Model:</strong> ${esc(d.model || 'N/A')}</div>
    <div><strong>Timestamp:</strong> ${esc(d.timestamp || 'N/A')}</div>
    ${d.spec_version ? `<div><strong>Spec:</strong> v${esc(d.spec_version)}</div>` : ''}
    <div><strong>Report generated:</strong> ${now}</div>
  </div>
</div>

<h2>Summary</h2>
<div class="stats-grid">
  <div class="stat-box"><div class="num stat-blue">${actions.length}</div><div class="label">Actions</div></div>
  <div class="stat-box"><div class="num stat-green">${totalPropsProved}</div><div class="label">Properties Proved</div></div>
  <div class="stat-box"><div class="num stat-blue">${totalRegions}</div><div class="label">Regions Decomposed</div></div>
  <div class="stat-box"><div class="num stat-blue">${totalTests}</div><div class="label">Tests Generated</div></div>
</div>

<div class="stats-grid">
  <div class="stat-box"><div class="num stat-green">${proved.length}</div><div class="label">Proofs</div></div>
  <div class="stat-box"><div class="num stat-red">${refuted.length}</div><div class="label">Refutations</div></div>
  <div class="stat-box"><div class="num stat-blue">${sat.length}</div><div class="label">Instances</div></div>
  <div class="stat-box"><div class="num stat-gray">${reasoningActions.length > 0 ? (totalMs / 1000).toFixed(1) + 's' : 'N/A'}</div><div class="label">Reasoning Time</div></div>
</div>

<h2>Action Trace</h2>
<table>
<thead><tr><th>#</th><th>Type</th><th>Label</th><th>Category</th><th>Rationale</th></tr></thead>
<tbody>`;

  for (const a of actions) {
    html += `<tr class="action-row">
      <td>${a.id}</td>
      <td>${esc(a.type)}</td>
      <td>${esc(a.label)}</td>
      <td>${esc(a.category)}</td>
      <td>${esc(a.rationale)}</td>
    </tr>`;
  }

  html += `</tbody></table>`;

  // Verification Goals
  const vgs = collectVGs();
  if (vgs.length) {
    html += `<h2 class="page-break">Verification Goals</h2>
    <table>
    <thead><tr><th>ID</th><th>Kind</th><th>Description</th><th>Status</th></tr></thead>
    <tbody>`;
    for (const vg of vgs) {
      const st = vg.status || 'pending';
      html += `<tr>
        <td>VG${vg.goal_id}</td>
        <td>${esc(vg.kind)}</td>
        <td>${esc(vg.description)}</td>
        <td><span class="badge badge-${st}">${st}</span></td>
      </tr>`;
    }
    html += `</tbody></table>`;

    // VG details
    for (const vg of vgs) {
      html += `<div class="section">
        <h3>VG${vg.goal_id}: ${esc(vg.description)}</h3>
        <div class="code">${esc(vg.src)}</div>`;
      if (vg.result?.proved?.properties) {
        html += `<table><thead><tr><th>Property</th><th>Status</th></tr></thead><tbody>`;
        for (const p of vg.result.proved.properties) {
          html += `<tr><td style="font-family:monospace;">${esc(p.name)}</td><td><span class="badge badge-${p.status}">${p.status}</span></td></tr>`;
        }
        html += `</tbody></table>`;
      }
      if (vg.result?.refuted) {
        html += `<h3 style="color:#b82030;">Counterexample</h3>
        <div class="code">${esc(vg.result.refuted.counterexample || JSON.stringify(vg.result.refuted))}</div>`;
      }
      if (vg.result?.sat) {
        html += `<h3 style="color:#0088b8;">Instance Found</h3>
        <div class="code">${esc(vg.result.sat.model?.src || '')}</div>`;
      }
      html += `</div>`;
    }
  }

  // Formalizations
  if (formalizations.length) {
    html += `<h2 class="page-break">Formal Model</h2>`;
    for (const a of formalizations) {
      const f = a.formalization;
      html += `<div class="section">
        <h3>${esc(a.label)} <span class="badge badge-${f.status}">${f.status}</span></h3>
        <div style="display:flex;gap:16px;">
          <div style="flex:1;"><strong>Source (${esc(f.src_lang)})</strong><div class="code">${esc(f.src_code)}</div></div>
          <div style="flex:1;"><strong>IML</strong><div class="code">${esc(f.iml_code)}</div></div>
        </div>
        ${f.symbols?.length ? `<div style="margin-top:4px;font-size:10px;color:#6a7a8c;">Symbols: <span style="font-family:monospace;">${f.symbols.join(', ')}</span></div>` : ''}
      </div>`;
    }
  }

  // Decompositions
  if (decompositions.length) {
    html += `<h2 class="page-break">Region Decompositions</h2>`;
    for (const a of decompositions) {
      const dec = a.decomposition;
      html += `<div class="section">
        <h3>${esc(dec.target_function)} — ${dec.regions.length} regions ${dec.complete ? '(complete)' : '(partial)'}</h3>
        <table><thead><tr><th>Region</th><th>Constraints</th><th>Invariant</th><th>Witness</th></tr></thead><tbody>`;
      dec.regions.forEach((r, idx) => {
        const wit = typeof r.model === 'object' ? Object.entries(r.model).map(([k,v]) => k+'='+v).join(', ') : String(r.model);
        html += `<tr>
          <td>R${idx+1}</td>
          <td style="font-family:monospace;font-size:9px;">${(r.constraints||[]).join(', ')}</td>
          <td style="font-family:monospace;">${esc(r.invariant)}</td>
          <td style="font-family:monospace;font-size:9px;">${esc(wit)}</td>
        </tr>`;
      });
      html += `</tbody></table></div>`;
    }
  }

  // Policies
  if (policies.length || props.length) {
    html += `<h2 class="page-break">Policy Compliance</h2>`;

    if (policies.length) {
      html += `<div class="stats-grid" style="grid-template-columns:repeat(3,1fr);">
        <div class="stat-box"><div class="num stat-green">${polPassed}</div><div class="label">Passed</div></div>
        <div class="stat-box"><div class="num stat-red">${polFailed}</div><div class="label">Failed</div></div>
        <div class="stat-box"><div class="num stat-gray">${polNA}</div><div class="label">N/A</div></div>
      </div>`;

      html += `<table><thead><tr><th>Policy</th><th>Severity</th><th>Status</th><th>Formula</th><th>Notes</th></tr></thead><tbody>`;
      for (const p of policies) {
        const ev = evalMap[p.policy_id] || {};
        const st = ev.status || 'unknown';
        const sevLabel = {error:'Critical',warning:'Moderate',info:'Info'}[p.severity] || p.severity;
        html += `<tr>
          <td><strong>${esc(p.name)}</strong><br><span style="font-size:9px;color:#6a7a8c;">${esc(p.description || '')}</span></td>
          <td><span class="badge badge-${p.severity}">${sevLabel}</span></td>
          <td><span class="badge badge-${st === 'not_applicable' ? 'na' : st}">${st}</span></td>
          <td style="font-family:monospace;font-size:9px;">${esc(p.formula || '')}</td>
          <td style="font-size:9px;">${esc(ev.note || '')}</td>
        </tr>`;
      }
      html += `</tbody></table>`;
    } else if (props.length) {
      html += `<table><thead><tr><th>Property</th><th>Status</th></tr></thead><tbody>`;
      for (const p of props) {
        html += `<tr>
          <td>${esc(p.name)}</td>
          <td><span class="badge badge-${p.passed ? 'passed' : 'failed'}">${p.passed ? 'passed' : 'failed'}</span></td>
        </tr>`;
      }
      html += `</tbody></table>`;
    }
  }

  // Outcome
  html += `<h2>Outcome</h2>
  <p><strong>${esc(d.outcome?.type || 'N/A')}</strong></p>
  <p>${esc(d.outcome?.summary || '')}</p>`;

  if (d.files_modified?.length) {
    html += `<h3>Files Modified</h3><ul>`;
    for (const f of d.files_modified) html += `<li style="font-family:monospace;">${esc(f)}</li>`;
    html += `</ul>`;
  }

  html += `
<div class="footer">
  <span>Generated by Ponens</span>
  <span>${esc(d.trace_id || '')} | ${now}</span>
</div>
</body></html>`;

  // Open in new window and trigger print
  const win = window.open('', '_blank');
  win.document.write(html);
  win.document.close();
  // Give it a moment to render, then print
  setTimeout(() => win.print(), 400);
}

// ============================================================
// Embedding API (PonensViewer)
// ============================================================
// Lets a host app (e.g. the CodeLogician desktop) mount the viewer into any element and drive it,
// instead of loading the standalone page. Usage from the host:
//   window.__ponensEmbedded = true;          // set BEFORE this script loads (skips demo auto-load)
//   host.innerHTML = <core/skeleton.html>;    // put the DOM skeleton in a container
//   <load core/viewer.css and this file>      // classic <script>, so these fns stay global
//   PonensViewer.mount(host, trace, { theme: 'dark' });
//   PonensViewer.switchView('policy'); PonensViewer.select(actionId);
window.PonensViewer = {
  mount: function (rootEl, trace, opts) {
    opts = opts || {};
    if (opts.theme) document.documentElement.setAttribute('data-theme', opts.theme);
    var sel = document.getElementById('demoSelector');
    if (sel) sel.style.display = 'none'; // a mounted trace is specific, not the demo gallery
    if (trace) loadTrace(trace);
    return window.PonensViewer;
  },
  loadTrace: function (t) { loadTrace(t); return this; },
  switchView: function (v) { switchView(v); return this; },
  select: function (id) {
    var av = document.querySelector('.top-view.active');
    var vid = av && av.id;
    if (vid === 'view-dag') selectDAGNode(id);
    else if (vid === 'view-policy') selectPolicy(id);
    else selectAction(id);
    return this;
  },
  openModal: function (kind, id) { openModal(kind, id); return this; },
  openRegionMap: function (id) { openRegionMap(id); return this; },
  openVerification: function (id) { openVerification(id); return this; },
  openResidual: function (id) { openResidual(id); return this; },
  setTheme: function (t) { document.documentElement.setAttribute('data-theme', t); return this; },
  destroy: function (rootEl) { if (rootEl) rootEl.innerHTML = ''; },
};

// --- Embedded walkthrough sync: a parent page (internal/walkthrough) drives which meta-step is in
// focus as the reader steps through the session. Focus drills the Flow view into that step. ----------
function _ponensApplyFocus(metaId) {
  try {
    if (typeof switchView === 'function') switchView('flow');
    window._flowZoom = 'meta';
    if (typeof focusMeta === 'function') focusMeta(metaId);
  } catch (e) { /* viewer not ready */ }
}
window.addEventListener('message', function (e) {
  var d = e.data || {};
  if (d.type === 'ponens:focus' && d.metaId) {
    window._pendingFocus = d.metaId;           // applied now if loaded, else after loadTrace
    if (traceData) _ponensApplyFocus(d.metaId);
  } else if (d.type === 'ponens:reset') {
    window._pendingFocus = null;
    try { window._focusMeta = null; if (traceData) renderFlow(traceData); } catch (e2) {}
  }
});
