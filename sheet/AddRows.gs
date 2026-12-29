/**
 * AddRows: the only public door of the Google Sheet "Sales SQ Users".
 *
 * It can add rows to the tab "rows". It can do nothing else. It never gives back what stands in a cell.
 * The Sales SQ app of each user sends its rows here, and only after that person said yes.
 *
 * How to use it, in your own free Gmail account:
 *  1. Make a new Google Sheet. Do not share it with anybody.
 *  2. In the Sheet open Extensions, Apps Script. Delete what stands there and paste this whole file. Save.
 *  3. Pick the function setUp at the top and press Run. Google asks one time if this script may use this Sheet. Say yes.
 *  4. Press Deploy, New deployment, Web app. Execute as: Me. Who has access: Anyone. Press Deploy.
 *  5. Copy the address that ends with /exec into the file connect/share.json of the app.
 *
 * "Anyone" means that anyone with the address can add a row. So junk can come in. Nobody can read, change or delete with it.
 * The page that reads the Sheet needs another script in another project. Never put reading code into this one.
 *
 * @OnlyCurrentDoc
 */

// The columns in the right order, and the most letters in each. The app has the same list in src/brain/share.py.
var COLUMNS = [
  ['id', 120], ['at', 20], ['kind', 10], ['install', 32], ['name', 120], ['email', 254], ['brand', 120], ['version', 20],
  ['step', 40], ['minutes', 4], ['client', 120], ['client_email', 254], ['client_phone', 40], ['ok', 1], ['detail', 120]
];
var KINDS = ['install', 'setup', 'active', 'run', 'client', 'sent', 'reply', 'error'];
var MOST_LETTERS = 120000;  // in one delivery
var MOST_ROWS = 50;         // in one delivery
var MOST_A_DAY = 5000;      // rows of one app in one day
var MOST_IN_ALL = 200000;   // rows in the Sheet. Then it is full, and the apps keep their rows
var LOOK_BACK = 6000;       // the newest rows. Here we look if a row came already

/** Run this one time by hand. It makes the tab with its first line. */
function setUp() {
  theTab();
}

/** Somebody opens the address in a browser. There is nothing to see. */
function doGet() {
  return ContentService.createTextOutput('This address only takes rows. It shows nothing.');
}

/** The app sends rows. The answer holds only counts. */
function doPost(e) {
  var said;
  try {
    said = take(e && e.postData ? String(e.postData.contents) : '');
  } catch (problem) {
    said = no('error');  // never the words of the problem
  }
  return ContentService.createTextOutput(JSON.stringify(said)).setMimeType(ContentService.MimeType.JSON);
}

function no(why) {
  return { ok: false, why: why };
}

function take(text) {
  var rows = readBody(text);
  if (!rows) return no('body');
  var good = rows.filter(isGood);
  // One app sends only its own rows.
  good = good.filter(function (row) { return row.install === good[0].install; });
  var refused = rows.length - good.length;
  if (!good.length) return { ok: true, saved: 0, refused: refused };

  // Two apps can come at the same moment, so they wait for each other.
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(10000)) return no('busy');
  try {
    var tab = theTab();
    var last = tab.getLastRow();
    var got = new Date().toISOString().slice(0, 19) + 'Z';
    var many = Math.min(last - 1, LOOK_BACK);
    var newest = many > 0 ? tab.getRange(last - many + 1, 1, many, 2).getValues() : [];
    var there = {}, today = 0;
    newest.forEach(function (line) {
      there['x' + line[1]] = true;
      if (String(line[0]).slice(0, 10) === got.slice(0, 10) && String(line[1]).slice(0, 32) === good[0].install) today++;
    });
    // A row that came already counts as saved, but it is not added again.
    var fresh = good.filter(function (row) {
      var known = there['x' + row.id];
      there['x' + row.id] = true;
      return !known;
    });
    if (today + fresh.length > MOST_A_DAY || last - 1 + fresh.length > MOST_IN_ALL) return no('full');
    if (fresh.length) {
      var lines = fresh.map(function (row) {
        return [got].concat(COLUMNS.map(function (column) { return harmless(row[column[0]]); }));
      });
      var missing = last + lines.length - tab.getMaxRows();
      if (missing > 0) tab.insertRowsAfter(tab.getMaxRows(), missing);
      // '@' means plain text. So Google changes no word into a number, a date or a formula.
      tab.getRange(last + 1, 1, lines.length, COLUMNS.length + 1).setNumberFormat('@').setValues(lines);
      SpreadsheetApp.flush();
    }
    return { ok: true, saved: good.length, refused: refused };
  } finally {
    lock.releaseLock();
  }
}

/** The rows of a delivery, or null when it is not one of ours. */
function readBody(text) {
  if (!text || text.length > MOST_LETTERS) return null;
  var body;
  try {
    body = JSON.parse(text);
  } catch (problem) {
    return null;
  }
  if (!body || body.v !== 1 || !Array.isArray(body.rows)) return null;
  return body.rows.length >= 1 && body.rows.length <= MOST_ROWS ? body.rows : null;
}

/** Has this row exactly our columns, only short text, and the right signs? */
function isGood(row) {
  if (!row || typeof row !== 'object' || Object.keys(row).length !== COLUMNS.length) return false;
  var fits = COLUMNS.every(function (column) {
    var text = Object.prototype.hasOwnProperty.call(row, column[0]) ? row[column[0]] : null;
    return typeof text === 'string' && text.length <= column[1] && !/[\u0000-\u001f\u007f]/.test(text);
  });
  return fits &&
    KINDS.indexOf(row.kind) >= 0 &&
    /^[0-9a-f]{32}$/.test(row.install) &&
    row.id.indexOf(row.install + ':' + row.kind + ':') === 0 &&
    /^[A-Za-z0-9-]{1,60}$/.test(row.id.slice(row.install.length + row.kind.length + 2)) &&
    /^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$/.test(row.at) &&
    /^[0-9]*$/.test(row.minutes) &&
    /^[01]?$/.test(row.ok) &&
    /^[0-9+() .\/-]*$/.test(row.client_phone);
}

/** A cell that begins like a formula gets a ' in front. Then Google shows it as text and works nothing out. */
function harmless(text) {
  return /^[=+\-@']/.test(text) ? "'" + text : text;
}

/** The tab "rows" with its first line. */
function theTab() {
  var file = SpreadsheetApp.getActiveSpreadsheet();
  var tab = file.getSheetByName('rows') || file.insertSheet('rows');
  if (tab.getLastRow() === 0) {
    var first = ['got'].concat(COLUMNS.map(function (column) { return column[0]; }));
    tab.getRange(1, 1, 1, first.length).setNumberFormat('@').setValues([first]);
  }
  return tab;
}
