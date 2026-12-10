/**
 * 公路橋梁填報助手 v6.6.1 — Google 試算表直寫端點（Google Apps Script）
 *
 * 使用方式：
 * 1. 開啟《115年北雲林自檢橋梁總表(請每日更新)》→ 上方選單「擴充功能」→「Apps Script」
 * 2. 將本檔全部程式碼貼入 Code.gs，把下方 SECRET_TOKEN 改成你們團隊自訂的密碼字串
 * 3. 右上角「部署」→「新增部署作業」→ 類型選「網頁應用程式」
 *    - 執行身分：「我」
 *    - 誰可以存取：「所有人」
 * 4. 複製部署後的「網頁應用程式網址」與你設定的 SECRET_TOKEN，貼進填報助手「工作進度溫度計 → 同步設定」即可。
 */

// 版本：程式「測試連線」時比對，太舊會提醒重新部署（改這個檔案時請一併加大版本號）
const SCRIPT_VERSION = '6.6.1';


const SECRET_TOKEN = 'yunlin-bridge-115';
const GUIDE_SHEET = '說明';
const GENERATED_TAG = '填報助手產生';
const COLOR_CHECK = '#f8cbad';    // 與系統資料不同：橘底
const COLOR_PATH = '#ffff00';     // 已填下橋路徑（尚未完成系統填寫）：橋名黃底
const COLOR_DONE = '#b7e1cd';     // 系統填寫完成：橋名綠底（優先於黃底）

function doPost(e) {
  try {
    const raw = (e && e.postData && e.postData.contents) ? e.postData.contents : '{}';
    const req = JSON.parse(raw);
    if (SECRET_TOKEN && req.token !== SECRET_TOKEN) {
      return jsonOut({ ok: false, error: '金鑰驗證失敗，請確認填報助手與 Apps Script 的金鑰一致' });
    }
    const action = String(req.action || '');
    if (action === 'ping') return jsonOut(handlePing());
    if (action === 'stats') return jsonOut(handleStats(req.sheet || ''));
    if (action === 'list_bridges') return jsonOut(handleListBridges(req.sheet || ''));
    if (action === 'sync_bridge') return jsonOut(handleSyncBridge(req));
    if (action === 'batch_inspect_dates') return jsonOut(handleBatchInspectDates(req));
    if (action === 'export_all') return jsonOut(handleExportAll());
    return jsonOut({ ok: false, error: '不支援的操作：' + action });
  } catch (err) {
    return jsonOut({ ok: false, error: String(err && err.message ? err.message : err) });
  }
}

function doGet() {
  return jsonOut({ ok: true, message: '公路橋梁填報助手 Apps Script 運作中（請使用 POST 呼叫）' });
}

function jsonOut(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

/** 與 bridgefill/core/bridge_list.py 的 key() 完全一致的表頭正規化 */
function normKey(text) {
  let s = String(text == null ? '' : text).normalize('NFKC');
  s = s.replace(/\s+/g, '');
  s = s.replace(/\(?\d{2,3}年\)?/g, '');
  s = s.replace(/須修正/g, '').replace(/檢測新增/g, '新增').replace(/≦/g, '<=').replace(/≧/g, '>=');
  s = s.replace(/\(列出過去維修紀錄\)|\(橋長\*淨寬\)|\(V\)|\(是[\/／、]?否\)|\(ch\d+(?:\.\d+)?\)/gi, '');
  s = s.replace(/[\/、]/g, '');
  return s.replace(/梁下橋下淨高/g, '梁下淨高');
}

/** 計算與 Python hashlib.sha1(...).hexdigest()[:8] 一致的內容識別碼 */
function contentStamp(value) {
  const text = String(value == null ? '' : value).normalize('NFKC').trim();
  const digest = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_1, text, Utilities.Charset.UTF_8);
  return digest.slice(0, 4).map(b => ('0' + ((b + 256) % 256).toString(16)).slice(-2)).join('');
}

function generatedState(val, note) {
  const m = String(note || '').match(/填報助手產生[\s\S]*?識別碼\s*([0-9a-f]{8})/);
  if (!m) return null;
  return contentStamp(val) === m[1] ? 'same' : 'edited';
}

function sameValue(a, b) {
  const sa = String(a == null ? '' : a).normalize('NFKC').trim();
  const sb = String(b == null ? '' : b).normalize('NFKC').trim();
  if (sa !== '' && sb !== '' && !isNaN(Number(sa)) && !isNaN(Number(sb))) {
    return Number(sa) === Number(sb);
  }
  return sa.replace(/\s+/g, '') === sb.replace(/\s+/g, '');
}

function toValue(v) {
  const s = String(v == null ? '' : v);
  if (/^-?\d+(?:\.\d+)?$/.test(s)) return Number(s);
  return s;
}

function sheetHeadersMap(sheet) {
  const lastCol = sheet.getLastColumn();
  if (lastCol < 1) return {};
  const row = sheet.getRange(1, 1, 1, lastCol).getValues()[0];
  const map = {};
  for (let i = 0; i < row.length; i++) {
    const k = normKey(row[i]);
    if (k && !map[k]) map[k] = i + 1;
  }
  return map;
}

const EXEMPT_KEYWORDS = [
  '已拆除', '已改建', '原橋改建', '重複建檔', '重覆建檔',
  '已移交', '待移交', '移交', '已損毀', '解除管養', '免檢',
];
const EMPTY_MARKERS = { '': 1, '無': 1, '無新增': 1, '-': 1, '—': 1, '–': 1, 'N/A': 1, 'n/a': 1, 'NA': 1, 'na': 1 };

function isGreenHex(hex) {
  let s = String(hex || '').trim().replace(/^#/, '');
  if (s.length === 8) s = s.slice(2);
  if (s.length !== 6) return false;
  const r = parseInt(s.slice(0, 2), 16);
  const g = parseInt(s.slice(2, 4), 16);
  const b = parseInt(s.slice(4, 6), 16);
  if (isNaN(r) || isNaN(g) || isNaN(b)) return false;
  return g >= 120 && g >= r + 10 && g >= b + 10;
}

function hasMeaningfulValue(val) {
  const s = String(val == null ? '' : val).trim();
  return s !== '' && !EMPTY_MARKERS[s];
}

function findExemptReason(specialNote, name, serial, nameStrike) {
  const hay = [specialNote, name, serial].map(v => String(v == null ? '' : v)).join(' ');
  for (const kw of EXEMPT_KEYWORDS) {
    if (hay.indexOf(kw) >= 0) return kw;
  }
  if (nameStrike) return '刪除線異動';
  return '';
}

function findSpecialCol(heads) {
  const exact = heads[normKey('其他檢測特殊情形\nex:水深無法檢測..')];
  if (exact) return exact;
  for (const k in heads) {
    if (k.indexOf('特殊情形') >= 0) return heads[k];
  }
  return 0;
}

function statusColumns(heads) {
  return {
    doneCol: heads[normKey('系統填寫完成')] || 0,
    pathCol: heads[normKey('下橋路徑(ABCD)')] || 0,
    heightCol: heads[normKey('本期梁下/橋下淨高(m)')] || 0,
    new1Col: heads[normKey('新增劣化(U=1)')] || 0,
    new2Col: heads[normKey('新增劣化(U=2)')] || 0,
    new3Col: heads[normKey('新增劣化(U≧3)')] || 0,
    specialCol: findSpecialCol(heads),
  };
}

function classifyRowStatus(r, nameBg, name, serial, cols, nameStrike) {
  const specialVal = cols.specialCol ? String(r[cols.specialCol - 1] || '').trim() : '';
  const exemptReason = findExemptReason(specialVal, name, serial, !!nameStrike);
  if (exemptReason) {
    return { done: false, done_kind: 'exempt', done_reason: '', exempt: true, exempt_reason: exemptReason };
  }
  const doneVal = cols.doneCol ? String(r[cols.doneCol - 1] || '').trim() : '';
  if (doneVal) {
    return { done: true, done_kind: 'program', done_reason: '系統填寫完成', exempt: false, exempt_reason: '' };
  }
  const reasons = [];
  if (isGreenHex(nameBg)) reasons.push('橋名綠底');
  if (cols.heightCol && hasMeaningfulValue(r[cols.heightCol - 1])) reasons.push('本期淨高');
  const newCols = [cols.new1Col, cols.new2Col, cols.new3Col];
  for (const nc of newCols) {
    if (nc && hasMeaningfulValue(r[nc - 1])) {
      reasons.push('新增劣化');
      break;
    }
  }
  if (reasons.length > 0) {
    return { done: true, done_kind: 'manual', done_reason: reasons.join('、'), exempt: false, exempt_reason: '' };
  }
  return { done: false, done_kind: '', done_reason: '', exempt: false, exempt_reason: '' };
}

function computeProgressStats(ss, onlySheet) {
  const sheets = ss.getSheets().filter(s => s.getName() !== GUIDE_SHEET && (!onlySheet || s.getName() === onlySheet));
  let total = 0, done = 0, doneProgram = 0, doneManual = 0, exempt = 0, withPath = 0;
  const bySheet = [];
  for (const sheet of sheets) {
    const lastRow = sheet.getLastRow();
    const lastCol = sheet.getLastColumn();
    if (lastRow < 2 || lastCol < 1) continue;
    const heads = sheetHeadersMap(sheet);
    const idCol = heads[normKey('二代系統ID')] || 0;
    const nameCol = heads[normKey('橋梁名稱')] || 0;
    if (!idCol && !nameCol) continue;
    const serialCol = heads[normKey('序號')] || 0;
    const cols = statusColumns(heads);
    const vals = sheet.getRange(2, 1, lastRow - 1, lastCol).getDisplayValues();
    const nameBgs = nameCol ? sheet.getRange(2, nameCol, lastRow - 1, 1).getBackgrounds() : null;
    const nameLines = nameCol ? sheet.getRange(2, nameCol, lastRow - 1, 1).getFontLines() : null;
    let sTotal = 0, sDone = 0, sProg = 0, sMan = 0, sEx = 0, sPath = 0;
    for (let i = 0; i < vals.length; i++) {
      const r = vals[i];
      const id = idCol ? String(r[idCol - 1] || '').trim() : '';
      const name = nameCol ? String(r[nameCol - 1] || '').trim() : '';
      if (!id && !name) continue;
      const serial = serialCol ? String(r[serialCol - 1] || '').trim() : '';
      const bg = nameBgs ? nameBgs[i][0] : '';
      const isStrike = nameLines ? (nameLines[i][0] === 'line-through') : false;
      const st = classifyRowStatus(r, bg, name, serial, cols, isStrike);
      sTotal++;
      if (st.exempt) sEx++;
      else if (st.done_kind === 'program') { sDone++; sProg++; }
      else if (st.done_kind === 'manual') { sDone++; sMan++; }
      if (cols.pathCol && String(r[cols.pathCol - 1] || '').trim()) sPath++;
    }
    total += sTotal;
    done += sDone;
    doneProgram += sProg;
    doneManual += sMan;
    exempt += sEx;
    withPath += sPath;
    bySheet.push({
      sheet: sheet.getName(),
      total: sTotal,
      active_total: sTotal - sEx,
      done: sDone,
      done_program: sProg,
      done_manual: sMan,
      exempt: sEx,
      with_path: sPath,
    });
  }
  return {
    total: total,
    active_total: total - exempt,
    done: done,
    done_program: doneProgram,
    done_manual: doneManual,
    exempt: exempt,
    with_path: withPath,
    by_sheet: bySheet,
  };
}

function handlePing() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const names = ss.getSheets().map(s => s.getName()).filter(n => n !== GUIDE_SHEET);
  return { ok: true, version: SCRIPT_VERSION, title: ss.getName(), sheets: names, sheet_url: ss.getUrl() };
}

function handleStats(onlySheet) {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  return { ok: true, title: ss.getName(), stats: computeProgressStats(ss, onlySheet) };
}

function handleListBridges(onlySheet) {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheets = ss.getSheets().filter(s => s.getName() !== GUIDE_SHEET && (!onlySheet || s.getName() === onlySheet));
  const bridges = [];
  let total = 0, done = 0, doneProgram = 0, doneManual = 0, exempt = 0, withPath = 0;
  const bySheet = [];
  for (const sheet of sheets) {
    const lastRow = sheet.getLastRow();
    const lastCol = sheet.getLastColumn();
    if (lastRow < 2 || lastCol < 1) continue;
    const heads = sheetHeadersMap(sheet);
    const idCol = heads[normKey('二代系統ID')] || 0;
    const nameCol = heads[normKey('橋梁名稱')] || 0;
    if (!idCol && !nameCol) continue;
    const serialCol = heads[normKey('序號')] || 0;
    const codeCol = heads[normKey('橋梁編號')] || 0;
    const spansCol = heads[normKey('跨數')] || heads[normKey('總橋孔數')] || 0;
    const auxCol = heads[normKey('輔助設備(A/B)')] || 0;
    const crossCol = heads[normKey('跨越物體')] || 0;
    const guardCol = heads[normKey('護欄高度不足(是/否)')] || 0;
    const wasteCol = heads[normKey('橋下堆積物(是/否)')] || 0;
    const saltCol = heads[normKey('疑似鹽害橋梁(是/否)')] || 0;
    const photoCol = heads[normKey('六張基本照片拍攝(是/否)')] || 0;
    const inspectDateCol = heads[normKey('系統檢測完成日期')] || heads[normKey('檢測完成日期')] || 0;
    const cols = statusColumns(heads);
    // 收集除核心基本／劣化欄以外的自訂欄位索引（單次 list_bridges 請求附帶已填布林／精簡值供表單完整性檢核）
    const coreIdxSet = {};
    [idCol, nameCol, serialCol, codeCol, spansCol, auxCol, crossCol, guardCol, wasteCol, saltCol, photoCol,
      inspectDateCol, cols.doneCol, cols.pathCol, cols.heightCol, cols.new1Col, cols.new2Col, cols.new3Col, cols.specialCol]
      .forEach(c => { if (c) coreIdxSet[c] = true; });
    const headEntries = Object.keys(heads).map(k => [k, heads[k]]).filter(pair => pair[1] && !coreIdxSet[pair[1]]);
    const vals = sheet.getRange(2, 1, lastRow - 1, lastCol).getDisplayValues();
    const nameBgs = nameCol ? sheet.getRange(2, nameCol, lastRow - 1, 1).getBackgrounds() : null;
    const nameLines = nameCol ? sheet.getRange(2, nameCol, lastRow - 1, 1).getFontLines() : null;
    let sTotal = 0, sDone = 0, sProg = 0, sMan = 0, sEx = 0, sPath = 0;
    for (let i = 0; i < vals.length; i++) {
      const r = vals[i];
      const id = idCol ? String(r[idCol - 1] || '').trim() : '';
      const name = nameCol ? String(r[nameCol - 1] || '').trim() : '';
      if (!id && !name) continue;
      const serial = serialCol ? String(r[serialCol - 1] || '').trim() : '';
      const doneVal = cols.doneCol ? String(r[cols.doneCol - 1] || '').trim() : '';
      const inspectDateVal = inspectDateCol ? String(r[inspectDateCol - 1] || '').trim().slice(0, 10) : '';
      const pathVal = cols.pathCol ? String(r[cols.pathCol - 1] || '').trim() : '';
      const specialVal = cols.specialCol ? String(r[cols.specialCol - 1] || '').trim() : '';
      const bg = nameBgs ? nameBgs[i][0] : '';
      const isStrike = nameLines ? (nameLines[i][0] === 'line-through') : false;
      const st = classifyRowStatus(r, bg, name, serial, cols, isStrike);
      sTotal++;
      if (st.exempt) sEx++;
      else if (st.done_kind === 'program') { sDone++; sProg++; }
      else if (st.done_kind === 'manual') { sDone++; sMan++; }
      if (pathVal) sPath++;
      const rowValues = {};
      if (st.done) {
        for (let h = 0; h < headEntries.length; h++) {
          const hk = headEntries[h][0];
          const cIdx = headEntries[h][1];
          const cv = String(r[cIdx - 1] || '').trim();
          if (cv) rowValues[hk] = cv.length > 40 ? cv.slice(0, 40) : cv;
        }
      }
      bridges.push({
        sheet: sheet.getName(),
        row: i + 2,
        serial: serial,
        id: id,
        code: codeCol ? String(r[codeCol - 1] || '').trim() : '',
        spans: spansCol ? String(r[spansCol - 1] || '').trim() : '',
        name: name,
        done: doneVal || (st.done_kind === 'manual' ? 'manual' : ''),
        done_date: doneVal,
        inspect_date: inspectDateVal,
        done_kind: st.done_kind,
        done_reason: st.done_reason,
        exempt: st.exempt,
        exempt_reason: st.exempt_reason,
        special_note: specialVal,
        name_strike: isStrike,
        access_path: pathVal,
        access_aux: auxCol ? String(r[auxCol - 1] || '').trim() : '',
        crossover: crossCol ? String(r[crossCol - 1] || '').trim() : '',
        new2: cols.new2Col ? String(r[cols.new2Col - 1] || '').trim().slice(0, 40) : '',
        height_now: cols.heightCol ? String(r[cols.heightCol - 1] || '').trim() : '',
        guard: guardCol ? String(r[guardCol - 1] || '').trim() : '',
        waste: wasteCol ? String(r[wasteCol - 1] || '').trim() : '',
        salt: saltCol ? String(r[saltCol - 1] || '').trim() : '',
        photos: photoCol ? String(r[photoCol - 1] || '').trim() : '',
        row_values: rowValues,
        has_completeness: true,
      });
    }
    total += sTotal;
    done += sDone;
    doneProgram += sProg;
    doneManual += sMan;
    exempt += sEx;
    withPath += sPath;
    bySheet.push({
      sheet: sheet.getName(),
      total: sTotal,
      active_total: sTotal - sEx,
      done: sDone,
      done_program: sProg,
      done_manual: sMan,
      exempt: sEx,
      with_path: sPath,
    });
  }
  return {
    ok: true,
    sheets: sheets.map(s => s.getName()),
    bridges: bridges,
    stats: {
      total: total,
      active_total: total - exempt,
      done: done,
      done_program: doneProgram,
      done_manual: doneManual,
      exempt: exempt,
      with_path: withPath,
      by_sheet: bySheet,
    },
  };
}

function findBridgeRow(ss, invId, code, name, onlySheet) {
  const sheets = ss.getSheets().filter(s => s.getName() !== GUIDE_SHEET && (!onlySheet || s.getName() === onlySheet));
  const tries = [
    [String(invId || '').trim(), normKey('二代系統ID')],
    [String(code || '').trim(), normKey('橋梁編號')],
    [String(name || '').trim(), normKey('橋梁名稱')],
  ];
  for (const [wanted, colKey] of tries) {
    if (!wanted) continue;
    for (const sheet of sheets) {
      const heads = sheetHeadersMap(sheet);
      const col = heads[colKey];
      const lastRow = sheet.getLastRow();
      if (!col || lastRow < 2) continue;
      const colVals = sheet.getRange(2, col, lastRow - 1, 1).getDisplayValues();
      for (let i = 0; i < colVals.length; i++) {
        if (colVals[i][0] !== '' && sameValue(colVals[i][0], wanted)) {
          return { sheet: sheet, row: i + 2, heads: heads };
        }
      }
    }
  }
  return null;
}

function computeRailingToBed(heightVal, railing, slab, girder) {
  if (!heightVal || railing === '' || slab === '' || girder === '') return '';
  const r = Number(railing), s = Number(slab), g = Number(girder);
  if (isNaN(r) || isNaN(s) || isNaN(g)) return '';
  const extra = r + s + g;
  const text = String(heightVal).normalize('NFKC').trim();
  const piers = [...text.matchAll(/\bP\s*0*(\d+)\s*[=:]\s*(\d+(?:\.\d+)?)/gi)];
  if (piers.length > 0) {
    return piers.map(m => 'P' + String(Number(m[1])).padStart(2, '0') + '=' + (Number(m[2]) + extra).toFixed(2)).join('\n');
  }
  const m = text.match(/\bH\s*[=:]\s*(\d+(?:\.\d+)?)/i) || text.match(/^(\d+(?:\.\d+)?)\s*m?$/i);
  if (m) return Number((Number(m[1]) + extra).toFixed(2));
  return '';
}

function handleSyncBridge(req) {
  const lock = LockService.getDocumentLock();
  lock.waitLock(25000);
  try {
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const found = findBridgeRow(ss, req.inventory_id, req.code, req.name, req.sheet || '');
    if (!found) {
      return { ok: false, error: `總表中找不到這座橋（二代系統ID ${req.inventory_id}、${req.name}）` };
    }
    const { sheet, row, heads } = found;
    const lastCol = Math.max(sheet.getLastColumn(), 1);
    const rowRange = sheet.getRange(row, 1, 1, lastCol);

    // 單次整列讀取（保留公式不被蓋掉），記憶體中完成所有變更後再單次批次寫回，速度提升 5~10 倍
    const displayVals = rowRange.getDisplayValues()[0];
    const formulas = rowRange.getFormulas()[0];
    const rawVals = rowRange.getValues()[0];
    const writeVals = rawVals.map((v, idx) => (formulas[idx] ? formulas[idx] : v));
    const bgs = rowRange.getBackgrounds()[0];
    const notes = rowRange.getNotes()[0];
    let dirtyVal = false, dirtyBg = false, dirtyNote = false;

    const setVal = (col, v) => {
      const idx = col - 1;
      const converted = toValue(v);
      writeVals[idx] = converted;
      displayVals[idx] = String(v == null ? '' : v);
      formulas[idx] = '';
      dirtyVal = true;
    };
    const setBg = (col, color) => {
      const idx = col - 1;
      const next = color || '#ffffff';
      if (String(bgs[idx] || '').toLowerCase() !== String(next).toLowerCase()) {
        bgs[idx] = color;
        dirtyBg = true;
      }
    };
    const setNote = (col, text) => {
      const idx = col - 1;
      const next = String(text || '');
      if (String(notes[idx] || '') !== next) {
        notes[idx] = next;
        dirtyNote = true;
      }
    };

    const today = Utilities.formatDate(new Date(), Session.getScriptTimeZone(), 'yyyy-MM-dd');
    const colKeys = req.column_keys || {};
    const colLabels = req.column_labels || {};
    const ticks = new Set(req.ticks || []);
    const preserveManual = req.preserve_manual !== false;
    const locked = new Set(req.locked || ['prior1', 'prior2', 'prior3', 'height_prior', 'repairs']);
    const forceUpdate = new Set(req.force_update || []);
    const report = [`${sheet.getName()} 第 ${row} 列：${req.name || req.inventory_id}`];

    // 1. 系統資料核對（空白填入；不同標橘底加附註，不覆寫）
    for (const [name, val] of Object.entries(req.system || {})) {
      const col = heads[colKeys[name]];
      if (!col || col > lastCol || val === '' || val == null) continue;
      const cur = String(displayVals[col - 1] || '').trim();
      if (cur === '') {
        setVal(col, val);
        report.push(`${colLabels[name] || name}：填入系統值 ${val}`);
      } else if (!sameValue(cur, val)) {
        setBg(col, COLOR_CHECK);
        setNote(col, `系統值：${val}（${today} 填報助手核對）`);
        report.push(`${colLabels[name] || name}：清單 ${cur} 與系統 ${val} 不同（已標橘底，未修改）`);
      }
    }

    // 2. 程式整理欄位（只寫入程式欄位，人工修改或既有無記號文字保留不覆寫；forceUpdate 時更新前期已維修）
    for (const [name, val] of Object.entries(req.values || {})) {
      const col = heads[colKeys[name]];
      if (!col || col > lastCol) continue;
      const cur = String(displayVals[col - 1] || '').trim();
      const note = String(notes[col - 1] || '');
      const state = generatedState(cur, note);

      if (!locked.has(name)) {
        // 本期資料不鎖定：每次以最新覆寫，移除舊的程式附註與「淨高與前期不同」橘底
        if (ticks.has(name) && !val && cur !== '') continue;
        if (name === 'photos' && cur === '是') continue;       // 六張基本照片已為「是」時不再重複寫入
        if (name === 'height_now' && !val) continue;
        if (cur !== String(val)) setVal(col, val);
        if (note && (note.indexOf(GENERATED_TAG) >= 0 || note.indexOf('淨高與前期不同') >= 0)) {
          setNote(col, '');
          if (String(bgs[col - 1] || '').toLowerCase() === String(COLOR_CHECK).toLowerCase()) setBg(col, null);
        }
        continue;
      }
      if (ticks.has(name) && !val && state === null && cur !== '') continue;
      if (state === 'edited') {
        report.push(`${colLabels[name] || name}：已人工修正，保留不覆寫`);
        continue;
      }
      if (!forceUpdate.has(name) && preserveManual && state === null && cur !== '' && cur !== '無' && name !== 'done' && !ticks.has(name)) {
        report.push(`${colLabels[name] || name}：已有人工內容，保留不覆寫`);
        continue;
      }
      if (name === 'height_prior' && cur !== '' && state === null) continue;

      if (cur !== String(val)) {
        setVal(col, val);
      }
      const stamp = contentStamp(val);
      setNote(col, `${GENERATED_TAG} ${today}｜識別碼 ${stamp}（修改這格後，程式同步時不會覆寫）`);
    }

    // 2b. 新增橋梁防漏：若三個「前期觀測劣化」欄在雲端全部空白，才由 prior_if_blank 補填一次
    const priorIfBlank = req.prior_if_blank || {};
    const priorKeys = ['prior1', 'prior2', 'prior3'].filter(k => Object.prototype.hasOwnProperty.call(priorIfBlank, k));
    if (priorKeys.length === 3) {
      const pCols = priorKeys.map(k => heads[colKeys[k]] || 0);
      if (pCols.every(c => c > 0 && c <= lastCol && String(displayVals[c - 1] || '').trim() === '')) {
        for (let i = 0; i < priorKeys.length; i++) {
          const val = String(priorIfBlank[priorKeys[i]] || '');
          if (val !== '') {
            setVal(pCols[i], val);
            setNote(pCols[i], `${GENERATED_TAG} ${today}｜識別碼 ${contentStamp(val)}（修改這格後，程式同步時不會覆寫）`);
          }
        }
        report.push('前期觀測劣化：雲端原為空白（新增橋），已自動補填前期劣化資料');
      }
    }

    // 2c. 本期有前期缺失標記「已維修」：追加至「過去維修紀錄」（保留原本歷史紀錄且不重複追加）
    const appendRepairs = Array.isArray(req.append_repairs) ? req.append_repairs.filter(s => String(s || '').trim()) : [];
    const repCol = heads[colKeys['repairs']];
    if (appendRepairs.length > 0 && repCol && repCol <= lastCol) {
      const curText = String(displayVals[repCol - 1] || '').trim();
      const existingLines = curText && curText !== '無' ? curText.split(/\r?\n/).map(s => s.trim()).filter(Boolean) : [];
      const normSet = new Set(existingLines.map(s => s.normalize('NFKC').replace(/\s+/g, '')));
      let addedCount = 0;
      for (const line of appendRepairs) {
        const clean = String(line).trim();
        const norm = clean.normalize('NFKC').replace(/\s+/g, '');
        if (!normSet.has(norm)) {
          existingLines.push(clean);
          normSet.add(norm);
          addedCount++;
        }
      }
      if (addedCount > 0) {
        const merged = existingLines.join('\n');
        setVal(repCol, merged);
        setNote(repCol, `${GENERATED_TAG} ${today}｜識別碼 ${contentStamp(merged)}（修改這格後，程式同步時不會覆寫）`);
        report.push(`過去維修紀錄：已追加 ${addedCount} 筆本期已維修項目（保留原有歷史紀錄）`);
      }
    }

    // 3. 多跨超過 8 墩或非公式時自動更新「欄杆至河床高度(m)」
    const rtbCol = heads[normKey('欄杆至河床高度(m)')];
    if (rtbCol && rtbCol <= lastCol) {
      const formula = formulas[rtbCol - 1];
      const hNowCol = heads[colKeys['height_now']];
      const hPriCol = heads[colKeys['height_prior']];
      const rCol = heads[colKeys['railing']];
      const sCol = heads[normKey('橋面板厚(m)')];
      const gCol = heads[normKey('大梁高度(m)')];
      if (rCol && sCol && gCol && (hNowCol || hPriCol)) {
        const hNow = (hNowCol && hNowCol <= lastCol) ? String(displayVals[hNowCol - 1] || '').trim() : '';
        const hPri = (hPriCol && hPriCol <= lastCol) ? String(displayVals[hPriCol - 1] || '').trim() : '';
        const activeH = hNow || hPri;
        const piers = [...String(activeH).matchAll(/\bP\s*0*(\d+)\s*[=:]/gi)];
        if (piers.length > 8 || (!formula && String(displayVals[rtbCol - 1] || '').trim() === '')) {
          const calc = computeRailingToBed(
            activeH,
            String(displayVals[rCol - 1] || '').trim(),
            String(displayVals[sCol - 1] || '').trim(),
            String(displayVals[gCol - 1] || '').trim()
          );
          if (calc !== '') setVal(rtbCol, calc);
        }
      }
    }

    // 4. 橋梁名稱兩階段自動上色：系統填寫完成有日期 → 綠底（優先）；否則下橋路徑有填 → 黃底
    const nameCol = heads[normKey('橋梁名稱')];
    if (nameCol && nameCol <= lastCol) {
      const doneCol = heads[normKey('系統填寫完成')];
      const pathCol = heads[normKey('下橋路徑(ABCD)')];
      const hasDone = (doneCol && doneCol <= lastCol) ? String(displayVals[doneCol - 1] || '').trim() !== '' : false;
      const hasPath = (pathCol && pathCol <= lastCol) ? String(displayVals[pathCol - 1] || '').trim() !== '' : false;
      if (hasDone) {
        setBg(nameCol, COLOR_DONE);
      } else if (hasPath) {
        setBg(nameCol, COLOR_PATH);
      }
    }

    // 單次整列批次寫回（至多 3 次 API 呼叫，大幅降低鎖定時間）
    if (dirtyVal) rowRange.setValues([writeVals]);
    if (dirtyBg) rowRange.setBackgrounds([bgs]);
    if (dirtyNote) rowRange.setNotes([notes]);

    return { ok: true, sheet: sheet.getName(), row: row, report: report };
  } finally {
    lock.releaseLock();
  }
}

function normIsoDate(v) {
  const s = String(v == null ? '' : v).trim().slice(0, 10);
  const m = s.match(/^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$/);
  if (!m) return '';
  return m[1] + '-' + String(Number(m[2])).padStart(2, '0') + '-' + String(Number(m[3])).padStart(2, '0');
}

/** v6.0.0：單次批次寫入多座橋的「系統檢測完成日期」至各工作表動態末欄（只需 1 次網路呼叫，全程 LockService 保護）。 */
function handleBatchInspectDates(req) {
  const lock = LockService.getDocumentLock();
  lock.waitLock(25000);
  try {
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const header = String(req.header || '系統檢測完成日期').trim() || '系統檢測完成日期';
    const headerKey = normKey(header);
    const items = Array.isArray(req.items) ? req.items : [];
    if (items.length === 0) {
      return { ok: true, updated: 0, skipped: 0, not_found: 0, columns_added: [], report: ['無待寫入項目'] };
    }

    // 一次讀取各工作表身分欄建立索引（只讀 1 次）
    const sheetInfos = [];
    const bySheetId = {};
    const byId = {};
    const bySheetCode = {};
    const bySheetName = {};
    const byName = {};
    const nameCounts = {};

    for (const sheet of ss.getSheets()) {
      if (sheet.getName() === GUIDE_SHEET) continue;
      const lastRow = sheet.getLastRow();
      const lastCol = sheet.getLastColumn();
      if (lastRow < 2 || lastCol < 1) continue;
      const heads = sheetHeadersMap(sheet);
      const idCol = heads[normKey('二代系統ID')] || 0;
      const codeCol = heads[normKey('橋梁編號')] || 0;
      const nameCol = heads[normKey('橋梁名稱')] || 0;
      if (!idCol && !nameCol) continue;

      const sname = sheet.getName();
      const idVals = idCol ? sheet.getRange(2, idCol, lastRow - 1, 1).getDisplayValues() : null;
      const codeVals = codeCol ? sheet.getRange(2, codeCol, lastRow - 1, 1).getDisplayValues() : null;
      const nameVals = nameCol ? sheet.getRange(2, nameCol, lastRow - 1, 1).getDisplayValues() : null;

      const info = {
        sheet: sheet,
        name: sname,
        lastRow: lastRow,
        lastCol: lastCol,
        heads: heads,
        pending: {},    // row (2..lastRow) -> inspect_date
      };
      sheetInfos.push(info);

      for (let i = 0; i < lastRow - 1; i++) {
        const rowNum = i + 2;
        const bid = idVals ? String(idVals[i][0] || '').trim().replace(/\.0+$/, '') : '';
        const bcode = codeVals ? String(codeVals[i][0] || '').trim() : '';
        const bname = nameVals ? String(nameVals[i][0] || '').trim().replace(/\s+/g, '') : '';
        if (!bid && !bname) continue;
        const target = { info: info, row: rowNum };
        if (bid) {
          bySheetId[sname + '|' + bid] = target;
          if (!byId[bid]) byId[bid] = target;
        }
        if (bcode) bySheetCode[sname + '|' + bcode] = target;
        if (bname) {
          bySheetName[sname + '|' + bname] = target;
          nameCounts[bname] = (nameCounts[bname] || 0) + 1;
          byName[bname] = target;
        }
      }
    }

    let notFound = 0;
    for (const item of items) {
      if (!item || typeof item !== 'object') continue;
      const newDate = normIsoDate(item.inspect_date);
      if (!newDate) continue;
      const sname = String(item.sheet || '').trim();
      const bid = String(item.inventory_id || item.id || '').trim().replace(/\.0+$/, '');
      const bcode = String(item.code || '').trim();
      const bname = String(item.name || '').trim().replace(/\s+/g, '');

      const hit =
        (sname && bid && bySheetId[sname + '|' + bid]) ||
        (bid && byId[bid]) ||
        (sname && bcode && bySheetCode[sname + '|' + bcode]) ||
        (sname && bname && bySheetName[sname + '|' + bname]) ||
        (bname && nameCounts[bname] === 1 && byName[bname]) ||
        null;
      if (!hit) {
        notFound++;
        continue;
      }
      const prev = hit.info.pending[hit.row] || '';
      if (!prev || newDate > prev) {
        hit.info.pending[hit.row] = newDate;
      }
    }

    let updated = 0;
    let skipped = 0;
    const columnsAdded = [];
    const sheetCounts = [];

    for (const info of sheetInfos) {
      const pendingRows = Object.keys(info.pending);
      if (pendingRows.length === 0) continue;

      let col = info.heads[headerKey] || 0;
      if (!col) {
        col = info.lastCol + 1;
        const headCell = info.sheet.getRange(1, col);
        headCell.setValue(header);
        if (col > 1) {
          info.sheet.getRange(1, col - 1).copyFormatToRange(info.sheet, col, col, 1, 1);
        }
        info.sheet.setColumnWidth(col, 118);
        columnsAdded.push(info.name);
      }

      const colRange = info.sheet.getRange(2, col, info.lastRow - 1, 1);
      const disp = colRange.getDisplayValues();
      const writeVals = colRange.getValues();
      let sheetUpd = 0;
      for (const rowKey of pendingRows) {
        const rNum = Number(rowKey);
        const idx = rNum - 2;
        const newDate = info.pending[rowKey];
        const curDate = normIsoDate(disp[idx][0]);
        if (curDate && curDate >= newDate) {
          skipped++;
          continue;
        }
        writeVals[idx][0] = newDate;
        updated++;
        sheetUpd++;
      }
      if (sheetUpd > 0) {
        colRange.setNumberFormat('@');
        colRange.setValues(writeVals);
        sheetCounts.push(`${info.name}：寫入 ${sheetUpd} 座`);
      }
    }

    const report = [`共更新 ${updated} 座橋梁之「${header}」（略過無須更新 ${skipped} 座，總表未找到 ${notFound} 座）`];
    if (columnsAdded.length > 0) {
      report.push(`已動態於末欄新增「${header}」工作表：${columnsAdded.join('、')}`);
    }
    return {
      ok: true,
      updated: updated,
      skipped: skipped,
      not_found: notFound,
      columns_added: columnsAdded,
      report: report.concat(sheetCounts),
    };
  } finally {
    lock.releaseLock();
  }
}

function handleExportAll() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const out = [];
  for (const sheet of ss.getSheets()) {
    if (sheet.getName() === GUIDE_SHEET) continue;
    const lastRow = sheet.getLastRow();
    const lastCol = sheet.getLastColumn();
    if (lastRow < 1 || lastCol < 1) continue;
    const headers = sheet.getRange(1, 1, 1, lastCol).getDisplayValues()[0];
    if (lastRow < 2) {
      out.push({ name: sheet.getName(), headers: headers, rows: [], fills: [], notes: [], strikes: [] });
      continue;
    }
    const range = sheet.getRange(2, 1, lastRow - 1, lastCol);
    const fontLines = range.getFontLines();
    out.push({
      name: sheet.getName(),
      headers: headers,
      rows: range.getDisplayValues(),
      fills: range.getBackgrounds(),
      notes: range.getNotes(),
      strikes: fontLines.map(row => row.map(fl => fl === 'line-through' ? 1 : 0)),
    });
  }
  return { ok: true, title: ss.getName(), sheets: out };
}
