/**
 * 公路橋梁填報助手 v6.7.0 — 劣化規則表完整雲端管理與同步端點（Google Apps Script）
 *
 * 使用步驟（完整雲端規則表模式，建議）：
 * 1. 在填報助手「其他功能 → ⚙ 設定 → 劣化規則與維修單價管理…」按「📤 產生雲端完整規則表 (.xlsx)…」
 *    （內含目前劣化說明與維修單價v3.xlsx 全部分頁＋「新增規則清單」「既有規則擴建」）
 * 2. 將該 .xlsx 上傳到 Google 雲端硬碟 →「檔案」→「另存為 Google 試算表」
 * 3. 開啟轉換後的 Google 試算表 → 上方選單「擴充功能」→「Apps Script」
 * 4. 將本檔全部程式碼貼入編輯區，把下方 SECRET_TOKEN 改成你們團隊自訂的金鑰字串
 * 5. 右上角「部署」→「新增部署作業」→ 類型選「網頁應用程式」
 *    - 執行身分：「我」
 *    - 誰可以存取：「所有人」
 * 6. 複製「網頁應用程式網址」與金鑰，貼進填報助手「劣化規則與維修單價管理…」即可。
 *    之後團隊直接於 Google 試算表維護所有規則工作表；程式同步時會自動下載並備份覆寫本機 v3.xlsx 備份檔。
 *
 * 向後相容：若試算表僅含「新增規則清單」與「既有規則擴建」（舊版），仍照常運作且不會覆寫本機 v3.xlsx。
 */

// 版本：程式「測試連線」時比對，太舊會提醒重新部署（改這個檔案時請一併加大版本號）
const SCRIPT_VERSION = '6.7.0';

const SECRET_TOKEN = 'bridge-rule';
const RULES_SHEET = '新增規則清單';
const EXPAND_SHEET = '既有規則擴建';
const GUIDE_SHEET = '使用與雲端連線說明';
const COLOR_PENDING = '#fff2cc'; // 待審核黃底
const AUX_SHEETS = { '新增規則清單': 1, '既有規則擴建': 1, '使用與雲端連線說明': 1 };
const FULL_RULE_MARKERS = ['通用規則', '引道路堤', '構件分類', '樣態同義詞', '構件劣化類型對照'];

const DEFAULT_HEADERS = [
  '狀態', '新增日期', '來源', '目標工作表', '劣化ID', '適用構件',
  '劣化類型', '劣化樣態', '維修工法',
  '處單價', '平方公尺單價', '公尺單價', '立方公尺單價', '式單價', '其他單位單價',
  '處理方式', '任一關鍵字', '必要關鍵字', '排除關鍵字', '備註範本', '說明',
];

const EXPAND_HEADERS = [
  '狀態', '記錄日期', '來源橋梁與備註', '既有工作表', '既有劣化ID', '適用構件',
  '既有劣化類型', '既有劣化樣態', '既有維修工法', '既有任一關鍵字',
  '本次新劣化類型', '本次新劣化樣態', '本次網站工法／單價',
  '相似度／推薦理由', '建議補充動作', '備註／整理說明',
];

function doPost(e) {
  try {
    const raw = (e && e.postData && e.postData.contents) ? e.postData.contents : '{}';
    const req = JSON.parse(raw);
    if (SECRET_TOKEN && req.token !== SECRET_TOKEN) {
      return jsonOut({ ok: false, error: '金鑰驗證失敗，請確認填報助手與 Apps Script 的金鑰一致' });
    }
    const action = String(req.action || '');
    if (action === 'ping') return jsonOut(handlePing());
    if (action === 'export_full_rules') return jsonOut(handleExportFullRules());
    if (action === 'import_full_rules') return jsonOut(handleImportFullRules(req));
    if (action === 'append_rules') return jsonOut(handleAppendRules(req));
    if (action === 'list_rules') return jsonOut(handleListRules());
    if (action === 'append_expansions') return jsonOut(handleAppendExpansions(req));
    if (action === 'list_expansions') return jsonOut(handleListExpansions());
    return jsonOut({ ok: false, error: '不支援的操作：' + action });
  } catch (err) {
    return jsonOut({ ok: false, error: String(err && err.message ? err.message : err) });
  }
}

function doGet() {
  return jsonOut({ ok: true, message: '公路橋梁填報助手規則管理 Apps Script v' + SCRIPT_VERSION + ' 運作中（請使用 POST 呼叫）' });
}

function jsonOut(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

function isFullRulesSpreadsheet(ss) {
  const names = ss.getSheets().map(s => s.getName());
  for (const m of FULL_RULE_MARKERS) {
    if (names.indexOf(m) >= 0) return true;
  }
  return false;
}

function ensureSheet(ss, sheetName, expectedHeaders, insertIndex, headerBg) {
  let sheet = ss.getSheetByName(sheetName);
  if (!sheet) {
    // 完整規則表模式時，把「新增規則清單」「既有規則擴建」放至末頁，保留說明／通用規則在前
    const useEnd = isFullRulesSpreadsheet(ss);
    sheet = (!useEnd && insertIndex != null) ? ss.insertSheet(sheetName, insertIndex) : ss.insertSheet(sheetName);
  }
  const headers = (expectedHeaders && expectedHeaders.length) ? expectedHeaders : DEFAULT_HEADERS;
  if (sheet.getLastRow() === 0) {
    sheet.getRange(1, 1, 1, headers.length).setValues([headers]);
    sheet.getRange(1, 1, 1, headers.length)
      .setBackground(headerBg || '#1e3a5f')
      .setFontColor('#ffffff')
      .setFontWeight('bold');
    sheet.setFrozenRows(1);
  }
  const lastCol = sheet.getLastColumn();
  const actualHeaders = sheet.getRange(1, 1, 1, lastCol).getDisplayValues()[0].map(h => String(h || '').trim());
  return { sheet, headers: actualHeaders };
}

function norm(v) {
  return String(v == null ? '' : v).normalize('NFKC').replace(/\s+/g, '').trim();
}

function handlePing() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const hasFull = isFullRulesSpreadsheet(ss);
  const rInfo = ensureSheet(ss, RULES_SHEET, DEFAULT_HEADERS, 0, '#1e3a5f');
  const eInfo = ensureSheet(ss, EXPAND_SHEET, EXPAND_HEADERS, 1, '#0f5132');
  const allSheets = ss.getSheets();
  const masterCount = allSheets.filter(s => !AUX_SHEETS[s.getName()]).length;
  const count = Math.max(0, rInfo.sheet.getLastRow() - 1);
  const expandCount = Math.max(0, eInfo.sheet.getLastRow() - 1);
  return {
    ok: true,
    version: SCRIPT_VERSION,
    title: ss.getName(),
    has_full_rules: hasFull,
    sheet_count: allSheets.length,
    master_sheet_count: masterCount,
    sheet: rInfo.sheet.getName(),
    expand_sheet: eInfo.sheet.getName(),
    count: count,
    expand_count: expandCount,
    sheet_url: ss.getUrl(),
  };
}

function handleExportFullRules() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const hasFull = isFullRulesSpreadsheet(ss);
  let newRulesRows = [];
  const rulesSheet = ss.getSheetByName(RULES_SHEET);
  if (rulesSheet && rulesSheet.getLastRow() >= 2 && rulesSheet.getLastColumn() >= 1) {
    const rHeaders = rulesSheet.getRange(1, 1, 1, rulesSheet.getLastColumn())
      .getDisplayValues()[0].map(h => String(h || '').trim());
    newRulesRows = readSheetRows(rulesSheet, rHeaders);
  }
  if (!hasFull) {
    return {
      ok: true,
      version: SCRIPT_VERSION,
      title: ss.getName(),
      sheet_url: ss.getUrl(),
      has_full_rules: false,
      sheets: [],
      new_rules_rows: newRulesRows,
    };
  }
  const out = [];
  for (const sheet of ss.getSheets()) {
    const sname = sheet.getName();
    if (AUX_SHEETS[sname]) continue;
    const lastRow = sheet.getLastRow();
    const lastCol = sheet.getLastColumn();
    if (lastRow < 1 || lastCol < 1) {
      out.push({ name: sname, rows: [], fills: [], merges: [], freeze_rows: 0, freeze_cols: 0 });
      continue;
    }
    const range = sheet.getRange(1, 1, lastRow, lastCol);
    const rawVals = range.getValues();
    const dispVals = range.getDisplayValues();
    const rawFills = range.getBackgrounds();
    const rows = rawVals.map((r, ri) => r.map((v, ci) => {
      if (v === '' || v == null) return '';
      if (typeof v === 'number') return v;
      if (v instanceof Date) return String(dispVals[ri][ci] || '');
      if (typeof v === 'boolean') return v ? 'TRUE' : 'FALSE';
      return String(v);
    }));
    const fills = rawFills.map(r => r.map(bg => {
      const s = String(bg || '').trim().toLowerCase();
      return (!s || s === '#ffffff' || s === '#fff') ? '' : s;
    }));
    const merges = range.getMergedRanges().map(mr => mr.getA1Notation());
    out.push({
      name: sname,
      rows: rows,
      fills: fills,
      merges: merges,
      freeze_rows: sheet.getFrozenRows() || 0,
      freeze_cols: sheet.getFrozenColumns() || 0,
    });
  }
  return {
    ok: true,
    version: SCRIPT_VERSION,
    title: ss.getName(),
    sheet_url: ss.getUrl(),
    has_full_rules: true,
    sheets: out,
    new_rules_rows: newRulesRows,
  };
}

function handleImportFullRules(req) {
  const lock = LockService.getDocumentLock();
  lock.waitLock(25000);
  try {
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const incoming = Array.isArray(req.sheets) ? req.sheets : [];
    const overwrite = !!req.overwrite;
    const created = [];
    const updated = [];
    const skipped = [];

    for (const item of incoming) {
      const sname = String((item && item.name) || '').trim();
      // 嚴格保護既有雲端輔助工作表，絕不覆寫「新增規則清單」「既有規則擴建」「使用與雲端連線說明」
      if (!sname || AUX_SHEETS[sname]) {
        if (sname) skipped.push(sname);
        continue;
      }
      let sheet = ss.getSheetByName(sname);
      const existed = !!sheet;
      if (existed && !overwrite) {
        skipped.push(sname);
        continue;
      }
      if (!sheet) {
        sheet = ss.insertSheet(sname);
        created.push(sname);
      } else {
        sheet.clear();
        updated.push(sname);
      }

      const rawRows = Array.isArray(item.rows) ? item.rows : [];
      const rowCount = rawRows.length;
      let colCount = 0;
      for (const r of rawRows) {
        if (Array.isArray(r) && r.length > colCount) colCount = r.length;
      }
      if (rowCount > 0 && colCount > 0) {
        const normRows = rawRows.map(r => {
          const arr = Array.isArray(r) ? r.slice(0, colCount) : [];
          while (arr.length < colCount) arr.push('');
          return arr.map(v => (v == null ? '' : v));
        });
        // 判斷標題列（第 1 列僅單格說明、第 2 列多格表頭 → 標題列為第 2 列）
        let headerRow = 1;
        if (rowCount >= 2) {
          const r0 = normRows[0].filter(v => v !== '' && v != null).length;
          const r1 = normRows[1].filter(v => v !== '' && v != null).length;
          if (r0 === 1 && r1 >= 2) headerRow = 2;
        }
        // 將「劣化ID」欄鎖定為純文字格式（@），避免 Google 試算表把 1-01 / 4-10 誤轉成日期
        const hdrCells = normRows[headerRow - 1] || [];
        for (let ci = 0; ci < colCount; ci++) {
          const hTxt = String(hdrCells[ci] || '').trim();
          if (hTxt === '劣化ID' || hTxt === '既有劣化ID') {
            sheet.getRange(1, ci + 1, rowCount, 1).setNumberFormat('@');
          }
        }
        const range = sheet.getRange(1, 1, rowCount, colCount);
        range.setValues(normRows);
        range.setFontFamily('Microsoft JhengHei').setFontSize(10).setVerticalAlignment('middle').setWrap(true);
        range.setBorder(true, true, true, true, true, true, '#cbd5e1', SpreadsheetApp.BorderStyle.SOLID);
        sheet.getRange(headerRow, 1, 1, colCount).setFontWeight('bold').setHorizontalAlignment('center');

        // 還原儲存格底色（深色底自動搭配白字確保可讀）
        const rawFills = Array.isArray(item.fills) ? item.fills : [];
        if (rawFills.length > 0) {
          const bgMatrix = [];
          const fgMatrix = [];
          let hasAnyBg = false;
          let hasDarkBg = false;
          for (let ri = 0; ri < rowCount; ri++) {
            const fRow = Array.isArray(rawFills[ri]) ? rawFills[ri] : [];
            const line = [];
            const fgLine = [];
            for (let ci = 0; ci < colCount; ci++) {
              const bg = String(fRow[ci] || '').trim();
              if (bg && /^#[0-9a-fA-F]{6}$/.test(bg) && bg.toLowerCase() !== '#ffffff') {
                line.push(bg);
                hasAnyBg = true;
                const rVal = parseInt(bg.slice(1, 3), 16);
                const gVal = parseInt(bg.slice(3, 5), 16);
                const bVal = parseInt(bg.slice(5, 7), 16);
                if (0.299 * rVal + 0.587 * gVal + 0.114 * bVal < 130) {
                  fgLine.push('#ffffff');
                  hasDarkBg = true;
                } else {
                  fgLine.push('#000000');
                }
              } else {
                line.push('#ffffff');
                fgLine.push('#000000');
              }
            }
            bgMatrix.push(line);
            fgMatrix.push(fgLine);
          }
          if (hasAnyBg) {
            range.setBackgrounds(bgMatrix);
            if (hasDarkBg) range.setFontColors(fgMatrix);
          }
        }

        // 還原欄寬
        const colWidths = Array.isArray(item.col_widths) ? item.col_widths : [];
        for (let ci = 0; ci < colCount && ci < colWidths.length; ci++) {
          const w = Number(colWidths[ci] || 0);
          if (w > 0) {
            const px = Math.max(60, Math.min(360, Math.round(w * 7.5)));
            sheet.setColumnWidth(ci + 1, px);
          }
        }

        // 還原合併格與凍結窗格
        const merges = Array.isArray(item.merges) ? item.merges : [];
        for (const ref of merges) {
          try {
            if (ref && String(ref).indexOf(':') > 0) sheet.getRange(String(ref)).merge();
          } catch (_e) {}
        }
        const fr = Number(item.freeze_rows || 0);
        const fc = Number(item.freeze_cols || 0);
        if (fr > 0) sheet.setFrozenRows(Math.min(fr, rowCount));
        if (fc > 0) sheet.setFrozenColumns(Math.min(fc, colCount));
      }
    }

    return {
      ok: true,
      version: SCRIPT_VERSION,
      title: ss.getName(),
      sheet_url: ss.getUrl(),
      created: created,
      updated: updated,
      skipped: skipped,
    };
  } finally {
    lock.releaseLock();
  }
}

function readSheetRows(sheet, headers) {
  const lastRow = sheet.getLastRow();
  if (lastRow < 2) return [];
  const vals = sheet.getRange(2, 1, lastRow - 1, headers.length).getDisplayValues();
  return vals.map(r => {
    const obj = {};
    for (let i = 0; i < headers.length; i++) obj[headers[i]] = r[i];
    return obj;
  });
}

function handleListRules() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const { sheet, headers } = ensureSheet(ss, RULES_SHEET, DEFAULT_HEADERS, 0, '#1e3a5f');
  return { ok: true, headers: headers, rows: readSheetRows(sheet, headers), sheet_url: ss.getUrl() };
}

function handleListExpansions() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const { sheet, headers } = ensureSheet(ss, EXPAND_SHEET, EXPAND_HEADERS, 1, '#0f5132');
  return { ok: true, headers: headers, rows: readSheetRows(sheet, headers), sheet_url: ss.getUrl() };
}

function appendUniqueRows(sheetName, defaultHeaders, insertIndex, headerBg, keyFields, dateField, req) {
  const lock = LockService.getDocumentLock();
  lock.waitLock(20000);
  try {
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    const { sheet, headers } = ensureSheet(ss, sheetName, req.headers || defaultHeaders, insertIndex, headerBg);
    const incoming = Array.isArray(req.rows) ? req.rows : [];
    if (!incoming.length) {
      return { ok: true, added: 0, skipped: 0, sheet: sheet.getName(), sheet_url: ss.getUrl() };
    }

    const idxMap = {};
    headers.forEach((h, i) => { if (h) idxMap[h] = i; });
    const existingKeys = new Set();
    const lastRow = sheet.getLastRow();
    if (lastRow >= 2) {
      const vals = sheet.getRange(2, 1, lastRow - 1, headers.length).getDisplayValues();
      for (const r of vals) {
        const k = keyFields.map(f => norm(idxMap[f] != null ? r[idxMap[f]] : '')).join('|');
        if (k.replace(/\|/g, '')) existingKeys.add(k);
      }
    }

    const toInsert = [];
    let skipped = 0;
    const nowStr = Utilities.formatDate(new Date(), Session.getScriptTimeZone(), 'yyyy-MM-dd HH:mm');
    for (const item of incoming) {
      const k = keyFields.map(f => norm(item[f])).join('|');
      if (existingKeys.has(k)) {
        skipped++;
        continue;
      }
      existingKeys.add(k);
      const rowArr = headers.map(h => {
        if (h === '狀態') return item[h] || '待審核';
        if (h === dateField) return item[h] || nowStr;
        const v = item[h];
        if (v === '' || v == null) return '';
        const s = String(v).trim();
        if (/單價$/.test(h) && /^\d+(?:\.\d+)?$/.test(s)) return Number(s);
        return s;
      });
      toInsert.push(rowArr);
    }

    if (toInsert.length > 0) {
      const startRow = sheet.getLastRow() + 1;
      const range = sheet.getRange(startRow, 1, toInsert.length, headers.length);
      range.setValues(toInsert);
      range.setVerticalAlignment('middle').setWrap(true);
      const statusCol = idxMap['狀態'];
      if (statusCol != null) {
        sheet.getRange(startRow, statusCol + 1, toInsert.length, 1)
          .setBackground(COLOR_PENDING)
          .setHorizontalAlignment('center');
      }
    }

    return {
      ok: true,
      added: toInsert.length,
      skipped: skipped,
      sheet: sheet.getName(),
      sheet_url: ss.getUrl(),
      title: ss.getName(),
    };
  } finally {
    lock.releaseLock();
  }
}

function handleAppendRules(req) {
  return appendUniqueRows(
    RULES_SHEET,
    DEFAULT_HEADERS,
    0,
    '#1e3a5f',
    ['目標工作表', '適用構件', '劣化類型', '劣化樣態', '維修工法'],
    '新增日期',
    req
  );
}

function handleAppendExpansions(req) {
  return appendUniqueRows(
    EXPAND_SHEET,
    EXPAND_HEADERS,
    1,
    '#0f5132',
    ['既有劣化ID', '適用構件', '本次新劣化類型', '本次新劣化樣態'],
    '記錄日期',
    req
  );
}
