/**
 * DATA ANALYST — A2 OHLC SESSION RECOVERY R02 — EXECUTABLE ISOLATED GAS FIXTURE & ROLLBACK
 *
 * TASK_ID: DA-A2-R02-GAS-FIXTURE-R01
 * AUTHORIZATION: OFFLINE_ONLY (for SANDBOX acceptance by Work A2 after Supervisor approval)
 *
 * Closures addressed:
 *   - B01: Isolated Script Properties namespace for checkpoint, scan day, and R02 directory chunks,
 *          with allowlist enforcement, namespace collision check, and UTF-8 byte capacity guard.
 *   - B02: Hard fail-closed block on UrlFetchApp, SSI authentication, Gemini, MailApp, Drive, and
 *          ScriptApp triggers; deterministic synthetic transport reused from test_r02.cjs.
 *   - B03: Strict Sheets confinement to authorized pre-existing scratch ranges only; hard block on
 *          insertSheet, insertRowsAfter/Before, deleteRows, and out-of-bounds range access.
 *
 * Top-level GAS entrypoints (zero global symbol collision with Ma.gs or SangLocThiTruong.gs):
 *   - daA2R02FixtureDefaultConfig()
 *   - daA2R02FixturePreflight(configOverride)
 *   - daA2R02FixturePersist(configOverride)
 *   - daA2R02FixtureResume(configOverride)
 *   - daA2R02FixtureRollback(configOverride)
 *
 * Hard limits:
 *   - Zero SSI calls, zero Gemini calls, zero network calls, zero triggers, zero new sheets/rows.
 *   - Does NOT modify production files or production Properties/Sheets keys.
 */

function daA2R02FixtureDefaultConfig() {
  return Object.freeze({
    taskId: 'DA-A2-R02-GAS-FIXTURE-R01',
    ownerGuard: 'DA_A2_R02_GAS_FIXTURE_R01_OWNED',
    namespace: 'DA_A2_R02_FIXTURE_R01_',
    day: '2026-12-24',
    fixedNow: '2026-12-24 19:15:00',
    runId: 'a2-r02-fixture-run-r01',
    directorySize: 2269,
    failAtCall: 2,
    propertiesBudget: Object.freeze({
      maxStoreBytes: 500000,
      maxValueBytes: 9000,
      safetyMarginBytes: 32000,
      projectedFixtureBytes: 48000
    }),
    scratchBinding: Object.freeze({
      cache: Object.freeze({
        sheetName: 'A2_R02_FIXTURE_SCRATCH',
        startRow: 1,
        startCol: 1,
        maxRows: 30,
        numCols: 6
      }),
      scan: Object.freeze({
        sheetName: 'A2_R02_FIXTURE_SCRATCH',
        startRow: 1,
        startCol: 8,
        maxRows: 60,
        numCols: 9
      })
    }),
    allowHostServicesOverride: false
  });
}

function daA2R02FixturePreflight(configOverride) {
  return daA2R02FixtureCore_.preflight(configOverride);
}

function daA2R02FixturePersist(configOverride) {
  return daA2R02FixtureCore_.persist(configOverride);
}

function daA2R02FixtureResume(configOverride) {
  return daA2R02FixtureCore_.resume(configOverride);
}

function daA2R02FixtureRollback(configOverride) {
  return daA2R02FixtureCore_.rollback(configOverride);
}

const daA2R02FixtureCore_ = (function() {
  'use strict';

  const TASK_ID = 'DA-A2-R02-GAS-FIXTURE-R01';
  const OWNER_GUARD = 'DA_A2_R02_GAS_FIXTURE_R01_OWNED';
  const NAMESPACE_REGEX = /^DA_A2_R02_FIXTURE_[A-Z0-9_]{1,32}_$/;
  const FORBIDDEN_PREFIXES = Object.freeze([
    'DA5_', 'SSI_', 'DA6_', 'DA_EOD', 'DA_GEMINI', 'HPG_'
  ]);
  const OWNERSHIP_SUFFIX = 'FIXTURE_OWNERSHIP';
  const TRANSPORT_SUFFIX = 'FIXTURE_TRANSPORT_STATE';
  const EXPECTED_PRICE_COLUMNS = Object.freeze([
    'symbol', 'exchange', 'attempt_day', 'last_saved_at', 'status', 'quotes_json'
  ]);
  const EXPECTED_SCAN_COLUMNS = Object.freeze([
    'scan_id', 'trade_date', 'retrieved_at', 'record_type', 'symbol',
    'exchange', 'status', 'source_url', 'details_json'
  ]);

  function utf8ByteLength_(str) {
    const s = String(str == null ? '' : str);
    let bytes = 0;
    for (let i = 0; i < s.length; i++) {
      const code = s.charCodeAt(i);
      if (code < 0x80) bytes += 1;
      else if (code < 0x800) bytes += 2;
      else if (code >= 0xd800 && code <= 0xdbff && i + 1 < s.length) {
        const next = s.charCodeAt(i + 1);
        if (next >= 0xdc00 && next <= 0xdfff) {
          bytes += 4;
          i++;
        } else {
          bytes += 3;
        }
      } else {
        bytes += 3;
      }
    }
    return bytes;
  }

  function isAllowedLogicalPropertyKey_(logicalKey) {
    if (logicalKey === 'DA5_SCAN_CHECKPOINT' || logicalKey === 'DA5_SSI_SCAN_DAY') return true;
    if (/^DA5_SCAN_DIRECTORY_R02_(META|[0-9]|1[0-1])$/.test(logicalKey)) return true;
    return false;
  }

  function isOwnedFixtureSuffix_(suffix) {
    return isAllowedLogicalPropertyKey_(suffix) ||
      suffix === OWNERSHIP_SUFFIX ||
      suffix === TRANSPORT_SUFFIX;
  }

  function mergeConfig_(override) {
    const base = daA2R02FixtureDefaultConfig();
    const o = override && typeof override === 'object' ? override : {};
    const pb = Object.assign({}, base.propertiesBudget, o.propertiesBudget || {});
    const sbIn = o.scratchBinding || {};
    const sb = {
      cache: Object.assign({}, base.scratchBinding.cache, sbIn.cache || {}),
      scan: Object.assign({}, base.scratchBinding.scan, sbIn.scan || {})
    };
    const cfg = {
      taskId: o.taskId != null ? String(o.taskId) : base.taskId,
      ownerGuard: o.ownerGuard != null ? String(o.ownerGuard) : base.ownerGuard,
      namespace: o.namespace != null ? String(o.namespace) : base.namespace,
      day: o.day != null ? String(o.day) : base.day,
      fixedNow: o.fixedNow != null ? String(o.fixedNow) : base.fixedNow,
      runId: o.runId != null ? String(o.runId) : base.runId,
      directorySize: o.directorySize != null ? Number(o.directorySize) : base.directorySize,
      failAtCall: o.failAtCall !== undefined ? o.failAtCall : base.failAtCall,
      emptyAtCall: o.emptyAtCall !== undefined ? o.emptyAtCall : null,
      staleAtCall: o.staleAtCall !== undefined ? o.staleAtCall : null,
      badReset: Boolean(o.badReset),
      simulateUnexpectedNetwork: Boolean(o.simulateUnexpectedNetwork),
      expectedSpreadsheetId: o.expectedSpreadsheetId ? String(o.expectedSpreadsheetId) : null,
      propertiesBudget: pb,
      scratchBinding: sb,
      hostServices: o.hostServices || null
    };
    validateConfig_(cfg);
    return cfg;
  }

  function validateNamespace_(ns) {
    if (typeof ns !== 'string' || !NAMESPACE_REGEX.test(ns)) {
      throw new Error('DA_FIXTURE_INVALID_NAMESPACE: must match ' + NAMESPACE_REGEX);
    }
    for (let i = 0; i < FORBIDDEN_PREFIXES.length; i++) {
      if (ns.startsWith(FORBIDDEN_PREFIXES[i])) {
        throw new Error('DA_FIXTURE_INVALID_NAMESPACE: forbidden prefix ' + FORBIDDEN_PREFIXES[i]);
      }
    }
  }

  function validateRangeSpec_(spec, expectedCols, label) {
    if (!spec || typeof spec.sheetName !== 'string' || !spec.sheetName.trim()) {
      throw new Error('DA_FIXTURE_INVALID_SCRATCH_SPEC: missing sheetName for ' + label);
    }
    const nums = ['startRow', 'startCol', 'maxRows', 'numCols'];
    for (let i = 0; i < nums.length; i++) {
      const v = spec[nums[i]];
      if (!Number.isInteger(v) || v < 1) {
        throw new Error('DA_FIXTURE_INVALID_SCRATCH_SPEC: invalid ' + nums[i] + ' for ' + label);
      }
    }
    if (spec.numCols !== expectedCols) {
      throw new Error('DA_FIXTURE_INVALID_SCRATCH_SPEC: ' + label + ' numCols must be ' + expectedCols);
    }
  }

  function rangesOverlap_(a, b) {
    if (a.sheetName !== b.sheetName) return false;
    const aRowEnd = a.startRow + a.maxRows - 1;
    const bRowEnd = b.startRow + b.maxRows - 1;
    const aColEnd = a.startCol + a.numCols - 1;
    const bColEnd = b.startCol + b.numCols - 1;
    const rowOverlap = a.startRow <= bRowEnd && b.startRow <= aRowEnd;
    const colOverlap = a.startCol <= bColEnd && b.startCol <= aColEnd;
    return rowOverlap && colOverlap;
  }

  function validateConfig_(cfg) {
    validateNamespace_(cfg.namespace);
    if (!/^\d{4}-\d{2}-\d{2}$/.test(cfg.day)) {
      throw new Error('DA_FIXTURE_INVALID_DAY: expected YYYY-MM-DD');
    }
    if (!Number.isInteger(cfg.directorySize) || cfg.directorySize < 1 || cfg.directorySize > 10000) {
      throw new Error('DA_FIXTURE_INVALID_DIRECTORY_SIZE');
    }
    const pb = cfg.propertiesBudget;
    if (!Number.isInteger(pb.maxStoreBytes) || pb.maxStoreBytes < 1000 ||
        !Number.isInteger(pb.maxValueBytes) || pb.maxValueBytes < 100 || pb.maxValueBytes > 9000 ||
        !Number.isInteger(pb.safetyMarginBytes) || pb.safetyMarginBytes < 0 ||
        !Number.isInteger(pb.projectedFixtureBytes) || pb.projectedFixtureBytes < 1) {
      throw new Error('DA_FIXTURE_INVALID_PROPERTIES_BUDGET');
    }
    validateRangeSpec_(cfg.scratchBinding.cache, EXPECTED_PRICE_COLUMNS.length, 'cache');
    validateRangeSpec_(cfg.scratchBinding.scan, EXPECTED_SCAN_COLUMNS.length, 'scan');
    if (rangesOverlap_(cfg.scratchBinding.cache, cfg.scratchBinding.scan)) {
      throw new Error('DA_FIXTURE_SCRATCH_RANGES_OVERLAP');
    }
  }

  function resolveHostServices_(cfg) {
    const h = cfg.hostServices || {};
    return {
      PropertiesService: h.PropertiesService || (typeof PropertiesService !== 'undefined' ? PropertiesService : null),
      SpreadsheetApp: h.SpreadsheetApp || (typeof SpreadsheetApp !== 'undefined' ? SpreadsheetApp : null),
      Utilities: h.Utilities || (typeof Utilities !== 'undefined' ? Utilities : null),
      Logger: h.Logger || (typeof Logger !== 'undefined' ? Logger : { log: function() {} })
    };
  }

  function measurePropertiesStore_(rawProps) {
    const all = rawProps.getProperties() || {};
    const keys = Object.keys(all);
    let totalBytes = 0;
    for (let i = 0; i < keys.length; i++) {
      const k = keys[i];
      totalBytes += utf8ByteLength_(k) + utf8ByteLength_(all[k]);
    }
    return { all: all, keys: keys, totalBytes: totalBytes };
  }

  /**
   * B01: Isolated Script Properties adapter with strict logical-key allowlist,
   * namespace prefixing, per-value 9KB limit, and atomic total-store capacity check.
   */
  function createIsolatedPropertiesAdapter_(rawProps, cfg, telemetry) {
    const ns = cfg.namespace;
    const pb = cfg.propertiesBudget;
    const effectiveLimit = pb.maxStoreBytes - pb.safetyMarginBytes;

    function mapKey_(logicalKey) {
      if (typeof logicalKey !== 'string' || !isAllowedLogicalPropertyKey_(logicalKey)) {
        telemetry.blockedPropertyAccesses.push(String(logicalKey));
        throw new Error('DA_FIXTURE_FORBIDDEN_PROPERTY_KEY: ' + String(logicalKey));
      }
      return ns + logicalKey;
    }

    function checkBatchCapacity_(physicalPairs) {
      const store = measurePropertiesStore_(rawProps);
      let projectedTotal = store.totalBytes;
      for (let i = 0; i < physicalPairs.length; i++) {
        const pair = physicalPairs[i];
        const k = pair[0];
        const v = pair[1];
        if (typeof v !== 'string') {
          throw new Error('DA_FIXTURE_INVALID_PROPERTY_VALUE: ' + k);
        }
        const valBytes = utf8ByteLength_(v);
        if (valBytes > pb.maxValueBytes || v.length > pb.maxValueBytes) {
          throw new Error('DA_FIXTURE_INSUFFICIENT_CAPACITY: value exceeds ' + pb.maxValueBytes + ' bytes for ' + k);
        }
        const oldBytes = Object.prototype.hasOwnProperty.call(store.all, k)
          ? (utf8ByteLength_(k) + utf8ByteLength_(store.all[k]))
          : 0;
        const newBytes = utf8ByteLength_(k) + valBytes;
        projectedTotal = projectedTotal - oldBytes + newBytes;
        store.all[k] = v;
      }
      if (projectedTotal > effectiveLimit) {
        throw new Error(
          'DA_FIXTURE_INSUFFICIENT_CAPACITY: projected=' + projectedTotal +
          ' > effectiveLimit=' + effectiveLimit +
          ' (maxStoreBytes=' + pb.maxStoreBytes + ', safetyMarginBytes=' + pb.safetyMarginBytes + ')'
        );
      }
      return projectedTotal;
    }

    return {
      getProperty: function(logicalKey) {
        const phys = mapKey_(logicalKey);
        return rawProps.getProperty(phys);
      },
      setProperty: function(logicalKey, value) {
        const phys = mapKey_(logicalKey);
        checkBatchCapacity_([[phys, value]]);
        rawProps.setProperty(phys, value);
        telemetry.propertyWrites.push(phys);
      },
      setProperties: function(obj) {
        const entries = Object.entries(obj || {});
        const mapped = [];
        const physObj = {};
        for (let i = 0; i < entries.length; i++) {
          const phys = mapKey_(entries[i][0]);
          const val = entries[i][1];
          mapped.push([phys, val]);
          physObj[phys] = val;
        }
        checkBatchCapacity_(mapped);
        rawProps.setProperties(physObj);
        for (let i = 0; i < mapped.length; i++) {
          telemetry.propertyWrites.push(mapped[i][0]);
        }
      },
      deleteProperty: function(logicalKey) {
        const phys = mapKey_(logicalKey);
        rawProps.deleteProperty(phys);
      },
      // Internal harness methods strictly scoped to ownership/transport metadata keys.
      _getMeta: function(suffix) {
        if (suffix !== OWNERSHIP_SUFFIX && suffix !== TRANSPORT_SUFFIX) {
          throw new Error('DA_FIXTURE_FORBIDDEN_META_KEY: ' + suffix);
        }
        return rawProps.getProperty(ns + suffix);
      },
      _setMeta: function(suffix, value) {
        if (suffix !== OWNERSHIP_SUFFIX && suffix !== TRANSPORT_SUFFIX) {
          throw new Error('DA_FIXTURE_FORBIDDEN_META_KEY: ' + suffix);
        }
        const phys = ns + suffix;
        checkBatchCapacity_([[phys, value]]);
        rawProps.setProperty(phys, value);
        telemetry.propertyWrites.push(phys);
      },
      _namespace: ns
    };
  }

  /**
   * B03: Bounded scratch-range sheet adapter.
   * Confines ALL reads and writes strictly to [startRow..endRow, startCol..endCol] on an
   * existing authorized sheet. Hard-blocks sheet creation and row/column insertion or deletion.
   */
  function resolveAuthorizedSpreadsheet_(hostSpreadsheetApp, cfg) {
    if (!hostSpreadsheetApp || typeof hostSpreadsheetApp.getActiveSpreadsheet !== 'function') {
      throw new Error('DA_FIXTURE_SPREADSHEET_UNAVAILABLE');
    }
    const book = hostSpreadsheetApp.getActiveSpreadsheet();
    if (!book) throw new Error('DA_FIXTURE_SPREADSHEET_UNAVAILABLE');
    if (cfg.expectedSpreadsheetId && book.getId() !== cfg.expectedSpreadsheetId) {
      throw new Error('DA_FIXTURE_SPREADSHEET_ID_MISMATCH');
    }
    return book;
  }

  function createBoundedScratchSheetAdapter_(book, spec, label, telemetry) {
    const realSheet = book.getSheetByName(spec.sheetName);
    if (!realSheet) {
      throw new Error('DA_FIXTURE_SCRATCH_SHEET_MISSING: ' + spec.sheetName + ' (insertSheet forbidden by B03)');
    }
    const physMaxRows = realSheet.getMaxRows();
    const physMaxCols = realSheet.getMaxColumns();
    const endRow = spec.startRow + spec.maxRows - 1;
    const endCol = spec.startCol + spec.numCols - 1;
    if (endRow > physMaxRows || endCol > physMaxCols) {
      throw new Error(
        'DA_FIXTURE_INSUFFICIENT_SHEET_CAPACITY: ' + label + ' requires R' + spec.startRow + 'C' + spec.startCol +
        ':R' + endRow + 'C' + endCol + ' but sheet max is R' + physMaxRows + 'C' + physMaxCols
      );
    }

    function assertVirtualRange_(vRow, vCol, nRows, nCols) {
      if (!Number.isInteger(vRow) || !Number.isInteger(vCol) ||
          !Number.isInteger(nRows) || !Number.isInteger(nCols) ||
          vRow < 1 || vCol < 1 || nRows < 1 || nCols < 1 ||
          (vRow + nRows - 1) > spec.maxRows || (vCol + nCols - 1) > spec.numCols) {
        telemetry.blockedSheetMutations.push(label + ':OOB:' + vRow + ',' + vCol + ',' + nRows + ',' + nCols);
        throw new Error('DA_FIXTURE_RANGE_OUT_OF_BOUNDS: ' + label);
      }
    }

    function getLastRow_() {
      const display = realSheet.getRange(spec.startRow, spec.startCol, spec.maxRows, spec.numCols).getDisplayValues();
      let last = 0;
      for (let r = 0; r < display.length; r++) {
        const row = display[r];
        for (let c = 0; c < row.length; c++) {
          if (String(row[c] == null ? '' : row[c]) !== '') {
            last = r + 1;
            break;
          }
        }
      }
      return last;
    }

    function getRange_(vRow, vCol, nRows, nCols) {
      const nr = nRows === undefined ? 1 : nRows;
      const nc = nCols === undefined ? 1 : nCols;
      assertVirtualRange_(vRow, vCol, nr, nc);
      const physRow = spec.startRow + vRow - 1;
      const physCol = spec.startCol + vCol - 1;
      const realRange = realSheet.getRange(physRow, physCol, nr, nc);
      return {
        getValues: function() {
          return realRange.getValues();
        },
        getDisplayValues: function() {
          return realRange.getDisplayValues();
        },
        setValues: function(matrix) {
          if (!Array.isArray(matrix) || matrix.length !== nr ||
              matrix.some(function(r) { return !Array.isArray(r) || r.length !== nc; })) {
            throw new Error('DA_FIXTURE_RANGE_SHAPE_MISMATCH: ' + label);
          }
          realRange.setValues(matrix);
          telemetry.sheetWrites.push({
            label: label,
            sheetName: spec.sheetName,
            physRow: physRow,
            physCol: physCol,
            numRows: nr,
            numCols: nc
          });
        }
      };
    }

    function forbidMutation_(methodName) {
      return function() {
        telemetry.blockedSheetMutations.push(label + ':' + methodName);
        throw new Error('DA_FIXTURE_SHEET_MUTATION_FORBIDDEN: ' + methodName + ' blocked by B03 on ' + label);
      };
    }

    return {
      getLastRow: getLastRow_,
      getMaxRows: function() {
        return spec.maxRows;
      },
      getMaxColumns: function() {
        return spec.numCols;
      },
      getRange: getRange_,
      appendRow: function(row) {
        if (!Array.isArray(row) || row.length < 1 || row.length > spec.numCols) {
          throw new Error('DA_FIXTURE_APPEND_ROW_INVALID: ' + label);
        }
        const nextRow = getLastRow_() + 1;
        if (nextRow > spec.maxRows) {
          telemetry.blockedSheetMutations.push(label + ':appendRow:CAPACITY');
          throw new Error('DA_FIXTURE_INSUFFICIENT_SHEET_CAPACITY: ' + label + ' exceeded maxRows=' + spec.maxRows);
        }
        const padded = row.slice();
        while (padded.length < spec.numCols) padded.push('');
        getRange_(nextRow, 1, 1, spec.numCols).setValues([padded]);
      },
      insertRowsAfter: forbidMutation_('insertRowsAfter'),
      insertRowsBefore: forbidMutation_('insertRowsBefore'),
      insertRowAfter: forbidMutation_('insertRowAfter'),
      insertRowBefore: forbidMutation_('insertRowBefore'),
      insertRows: forbidMutation_('insertRows'),
      insertColumnsAfter: forbidMutation_('insertColumnsAfter'),
      deleteRow: forbidMutation_('deleteRow'),
      deleteRows: forbidMutation_('deleteRows'),
      clear: forbidMutation_('clear'),
      _countNonEmptyCells: function() {
        const display = realSheet.getRange(spec.startRow, spec.startCol, spec.maxRows, spec.numCols).getDisplayValues();
        let nonEmpty = 0;
        for (let r = 0; r < display.length; r++) {
          for (let c = 0; c < display[r].length; c++) {
            if (String(display[r][c] == null ? '' : display[r][c]) !== '') nonEmpty++;
          }
        }
        return nonEmpty;
      },
      _clearBoundedScratchRange: function() {
        const emptyMatrix = [];
        for (let r = 0; r < spec.maxRows; r++) {
          const row = [];
          for (let c = 0; c < spec.numCols; c++) row.push('');
          emptyMatrix.push(row);
        }
        realSheet.getRange(spec.startRow, spec.startCol, spec.maxRows, spec.numCols).setValues(emptyMatrix);
        return spec.maxRows * spec.numCols;
      },
      _spec: spec
    };
  }

  /**
   * Deterministic 2,269-record synthetic directory reused from test_r02.cjs.
   */
  function makeSyntheticDirectory_(boards, n) {
    const inventory = new Map();
    for (let i = 0; i < n; i++) {
      const symbol = 'X' + i.toString(36).toUpperCase().padStart(3, '0');
      inventory.set(symbol, { symbol: symbol, board: boards[i % 3], equityEligible: false });
    }
    for (let i = 0; i < Math.min(8, n); i++) {
      inventory.delete('X' + i.toString(36).toUpperCase().padStart(3, '0'));
      const symbol = 'Z' + i.toString(36).toUpperCase().padStart(2, '0');
      inventory.set(symbol, { symbol: symbol, board: boards[i % 3], equityEligible: true });
    }
    const vals = [...inventory.values()];
    return {
      inventory: inventory,
      coverage: boards.map(function(board) {
        return {
          board: board,
          status: 'RECEIVED',
          count: vals.filter(function(x) { return x.board === board; }).length
        };
      })
    };
  }

  /**
   * Complete transitive dependency closure from R02 source (Ma.gs + R02-patched SangLocThiTruong.gs)
   * executed strictly inside an isolated closure with B01/B02/B03 adapters bound.
   */
  function buildIsolatedR02Runtime_(env) {
    const cfg = env.cfg;
    const telemetry = env.telemetry;
    const transportState = env.transportState;

    // B01: Isolated Script Properties
    const PropertiesService = Object.freeze({
      getScriptProperties: function() { return env.isolatedProps; },
      getUserProperties: function() { throw new Error('DA_FIXTURE_EXTERNAL_SERVICE_BLOCKED: UserProperties'); },
      getDocumentProperties: function() { throw new Error('DA_FIXTURE_EXTERNAL_SERVICE_BLOCKED: DocumentProperties'); }
    });

    // B03: SpreadsheetApp confined to flush() only inside R02 core
    const SpreadsheetApp = Object.freeze({
      flush: function() {
        if (env.hostSpreadsheetApp && typeof env.hostSpreadsheetApp.flush === 'function') {
          env.hostSpreadsheetApp.flush();
        }
        telemetry.flushCalls++;
      },
      create: function() { throw new Error('DA_FIXTURE_SHEET_MUTATION_FORBIDDEN: SpreadsheetApp.create'); },
      openById: function() { throw new Error('DA_FIXTURE_SHEET_MUTATION_FORBIDDEN: SpreadsheetApp.openById'); },
      getActiveSpreadsheet: function() { throw new Error('DA_FIXTURE_SHEET_MUTATION_FORBIDDEN: direct getActiveSpreadsheet blocked'); }
    });

    // B02: Hard fail-closed network & external service blockers
    const UrlFetchApp = Object.freeze({
      fetch: function(url) {
        telemetry.unexpectedNetworkCalls++;
        throw new Error('DA_FIXTURE_UNEXPECTED_NETWORK: UrlFetchApp.fetch blocked (' + String(url || '').slice(0, 120) + ')');
      },
      fetchAll: function() {
        telemetry.unexpectedNetworkCalls++;
        throw new Error('DA_FIXTURE_UNEXPECTED_NETWORK: UrlFetchApp.fetchAll blocked');
      },
      getRequest: function() {
        telemetry.unexpectedNetworkCalls++;
        throw new Error('DA_FIXTURE_UNEXPECTED_NETWORK: UrlFetchApp.getRequest blocked');
      }
    });

    const MailApp = Object.freeze({
      sendEmail: function() { throw new Error('DA_FIXTURE_EXTERNAL_SERVICE_BLOCKED: MailApp.sendEmail'); },
      getRemainingDailyQuota: function() { throw new Error('DA_FIXTURE_EXTERNAL_SERVICE_BLOCKED: MailApp'); }
    });

    const ScriptApp = Object.freeze({
      newTrigger: function() { throw new Error('DA_FIXTURE_EXTERNAL_SERVICE_BLOCKED: ScriptApp.newTrigger'); },
      getOAuthToken: function() { throw new Error('DA_FIXTURE_EXTERNAL_SERVICE_BLOCKED: ScriptApp.getOAuthToken'); }
    });

    const Drive = Object.freeze({
      Files: Object.freeze({
        create: function() { throw new Error('DA_FIXTURE_EXTERNAL_SERVICE_BLOCKED: Drive.Files.create'); }
      })
    });

    const Utilities = Object.freeze({
      getUuid: function() {
        return cfg.runId;
      },
      DigestAlgorithm: env.hostUtilities.DigestAlgorithm,
      Charset: env.hostUtilities.Charset,
      computeDigest: function(algo, text, charset) {
        return env.hostUtilities.computeDigest(algo, text, charset);
      },
      formatDate: function(date, tz, fmt) {
        return env.hostUtilities.formatDate(date, tz, fmt);
      }
    });

    const Logger = Object.freeze({
      log: function(msg) {
        telemetry.logs.push(String(msg));
        if (env.hostLogger && typeof env.hostLogger.log === 'function') {
          env.hostLogger.log(String(msg));
        }
      }
    });

    // =========================================================================
    // TRANSITIVE DEPENDENCY CLOSURE FROM R02 SOURCE (21 core symbols)
    // =========================================================================

    // [1/21] Ma.gs:9-14 (timezone only; no production spreadsheetId bound)
    const DA = Object.freeze({
      timezone: 'Asia/Ho_Chi_Minh'
    });

    // [2/21] Ma.gs:806-813
    function daAiDate_(x) {
      if (Object.prototype.toString.call(x) === '[object Date]' && !isNaN(x.getTime()))
        return Utilities.formatDate(x, DA.timezone, 'yyyy-MM-dd');
      const s = String(x == null ? '' : x).trim();
      if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;
      if (/^\d{4}\/\d{2}\/\d{2}$/.test(s)) return s.replace(/\//g, '-');
      return '';
    }

    // [3/21] Ma.gs:815-821
    function daAiNumber_(x) {
      if (typeof x === 'number') return Number.isFinite(x) ? x : null;
      if (typeof x === 'string' && /^-?\d+(?:\.\d+)?$/.test(x.trim())) {
        const n = Number(x); return Number.isFinite(n) ? n : null;
      }
      return null;
    }

    // [4/21] SangLocThiTruong.gs:102-115
    const DA5 = Object.freeze({
      boards: ['HOSE', 'HNX', 'UPCOM'],
      capital: 280000,
      warningLoss: 28000,
      maxLoss: 42000,
      minVolume: 50000,
      maxPe: 25,
      maxFinalists: 3,
      maxCandidateFetches: 8,
      lotRules: 'https://www.ssi.com.vn/khach-hang-ca-nhan/quy-dinh-giao-dich/quy-dinh-giao-dich-co-phieu',
      directorySource: 'https://developers.ssi.com.vn/en/docs/api-reference/data-securitiesByBoard',
      columns: ['scan_id', 'trade_date', 'retrieved_at', 'record_type', 'symbol', 'exchange', 'status',
        'source_url', 'details_json']
    });

    // [5/21] SangLocThiTruong.gs:326
    const DA5_PRICE_COLUMNS = ['symbol', 'exchange', 'attempt_day', 'last_saved_at', 'status', 'quotes_json'];

    // [6/21] SangLocThiTruong.gs:700
    const DA5_DIR_R02 = Object.freeze({ prefix: 'DA5_SCAN_DIRECTORY_R02_', chunk: 6000, maxChunks: 12 });

    // [7/21] SangLocThiTruong.gs:217-240
    function da5Price_(rows, day, liquidityOnly = false) {
      const days = new Map();
      const conflicts = new Set();
      for (const row of rows) {
        if (!row.day || row.day > day || !row.id || !/^https:\/\//i.test(row.url) ||
            !['PENDING', 'VERIFIED'].includes(row.status) || !(row.close > 0 && row.volume > 0)) continue;
        const current = days.get(row.day);
        if (current && (current.close !== row.close || current.volume !== row.volume)) {
          conflicts.add(row.day);
        } else if (!current || current.status !== 'VERIFIED') days.set(row.day, row);
      }
      for (const key of conflicts) days.delete(key);
      const dates = [...days.keys()].sort().slice(-20);
      const last = dates.length ? days.get(dates[dates.length - 1]) : null;
      if (!last || conflicts.has(day) || last.day !== day || dates.length < 20) return { last, qualified: false };
      const sample = dates.map(date => days.get(date));
      const volumes = sample.map(x => x.volume).sort((a, b) => a - b);
      const medianVolume = (volumes[9] + volumes[10]) / 2;
      if (liquidityOnly) return { last, medianVolume };
      const sma20 = sample.reduce((sum, item) => sum + item.close, 0) / 20;
      const trend = last.close / sma20 - 1;
      return {
        last, qualified: medianVolume >= DA5.minVolume && trend > 0, trend, medianVolume, sma20,
        allVerified: sample.every(row => row.status === 'VERIFIED')
      };
    }

    // [8/21] SangLocThiTruong.gs:242-258
    function da5Rank_(directory, watchlist, prices, finance, day) {
      const excluded = new Set(watchlist);
      const evaluated = [];
      for (const [symbol, listing] of directory) {
        if (excluded.has(symbol) || listing.board === 'AMBIGUOUS') continue;
        const history = da5Price_(prices.get(symbol) || [], day);
        const fact = listing.equityEligible === false ? null : finance.get(symbol);
        const pe = fact && history.last && history.last.day === day ? history.last.close / fact.eps : null;
        const eligible = Boolean(history.qualified && pe > 0 && pe <= DA5.maxPe);
        evaluated.push({ ...listing, history, fact, pe, eligible });
      }
      const picked = evaluated.filter(row => row.eligible).sort((a, b) =>
        b.history.trend - a.history.trend || a.pe - b.pe ||
        b.history.medianVolume - a.history.medianVolume || a.symbol.localeCompare(b.symbol)
      ).slice(0, DA5.maxFinalists);
      return { evaluated, picked };
    }

    // [9/21] SangLocThiTruong.gs:360-367
    function da5MergeMarketQuotes_(prices, symbol, quotes) {
      const original = prices.get(symbol) || [];
      const incomingIds = new Set(quotes.map(q => q.id));
      const verifiedDays = new Set(original.filter(q => q.status === 'VERIFIED').map(q => q.day));
      const kept = original.filter(q => q.status === 'VERIFIED' || !incomingIds.has(q.id));
      prices.set(symbol, kept.concat(quotes.filter(q => !verifiedDays.has(q.day))));
    }

    // [10/21] SangLocThiTruong.gs:343-358 (R02 patched)
    function da5OpenPriceCache_(prices, create = true, inventory = null) {
      const sheet = da5DataSheet_('Market_Scan_OHLC', DA5_PRICE_COLUMNS, create);
      const entries = new Map();
      if (!sheet) return { sheet: null, entries };
      const size = sheet.getLastRow() - 1;
      if (size > 0) sheet.getRange(2, 1, size, DA5_PRICE_COLUMNS.length).getValues().forEach((row, i) => {
        const symbol = String(row[0]);
        if (!/^[A-Z][A-Z0-9]{2}$/.test(symbol)) return;
        if (entries.has(symbol)) throw new Error('DA5_DUPLICATE_PRICE_CACHE ' + symbol);
        const quotes = JSON.parse(String(row[5] || '[]'));
        if (!Array.isArray(quotes)) throw new Error('DA5_INVALID_PRICE_CACHE ' + symbol);
        entries.set(symbol, { row: i + 2, board: String(row[1]), attempt: daAiDate_(row[2]), saved: String(row[3] || ''), status: String(row[4]), quotes });
        if (!inventory || inventory.get(symbol)?.board === String(row[1])) da5MergeMarketQuotes_(prices, symbol, quotes);
      });
      return { sheet, entries };
    }

    // [11/21] SangLocThiTruong.gs:369-407
    function da5SelectMarketSymbols_(inventory, watchlist, prices, finance, cache, day) {
      const excluded = new Set(watchlist);
      const buckets = new Map(DA5.boards.map(board => [board, []]));
      for (const [symbol, stock] of inventory) {
        if (excluded.has(symbol) || !stock.equityEligible || !buckets.has(stock.board)) continue;
        const entry = cache.get(symbol);
        if (entry?.attempt === day || da5Price_(prices.get(symbol) || [], day).sma20 != null) continue;
        buckets.get(stock.board).push(symbol);
      }
      function rotationKey(symbol) {
        let hash = 2166136261;
        for (const c of day + '/' + symbol) hash = Math.imul(hash ^ c.charCodeAt(0), 16777619);
        hash ^= hash >>> 16;
        hash = Math.imul(hash, 0x85ebca6b);
        return (hash ^ (hash >>> 13)) >>> 0;
      }
      const oldestFirst = (a, b) =>
        (cache.get(a)?.attempt || '').localeCompare(cache.get(b)?.attempt || '') || rotationKey(a) - rotationKey(b);
      const offset = Math.floor(Date.parse(day + 'T00:00:00Z') / 86400000) % DA5.boards.length;
      const boards = DA5.boards.slice(offset).concat(DA5.boards.slice(0, offset));
      for (const symbols of buckets.values()) symbols.sort(oldestFirst);
      const priority = [...buckets.values()].flat().filter(symbol => finance.has(symbol)).sort(oldestFirst)
        .slice(0, Math.floor(DA5.maxCandidateFetches / 2));
      const selected = new Set(priority);
      for (const symbols of buckets.values()) {
        for (let i = symbols.length - 1; i >= 0; i--) if (selected.has(symbols[i])) symbols.splice(i, 1);
      }
      while (selected.size < DA5.maxCandidateFetches) {
        const count = selected.size;
        for (const board of boards) {
          const symbol = buckets.get(board).shift();
          if (symbol) selected.add(symbol);
          if (selected.size >= DA5.maxCandidateFetches) break;
        }
        if (count === selected.size) break;
      }
      return [...selected];
    }

    // [12/21] SangLocThiTruong.gs:702-705 (R02)
    function da5DirectoryDigest_(raw) {
      return Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, raw, Utilities.Charset.UTF_8)
        .map(x => (x & 255).toString(16).padStart(2, '0')).join('');
    }

    // [13/21] SangLocThiTruong.gs:707-720 (R02)
    function da5PersistDirectoryR02_(props, day, directory) {
      const raw = JSON.stringify({
        day, coverage: directory.coverage,
        items: [...directory.inventory].map(([symbol, item]) => [symbol, DA5.boards.concat('AMBIGUOUS').indexOf(item.board), item.equityEligible === true ? 1 : 0])
      });
      const n = Math.ceil(raw.length / DA5_DIR_R02.chunk);
      if (!n || n > DA5_DIR_R02.maxChunks || /[^\x20-\x7e]/.test(raw)) throw new Error('DA5_DIRECTORY_SNAPSHOT_BOUND');
      const chunks = {};
      for (let i = 0; i < n; i++) chunks[DA5_DIR_R02.prefix + i] = raw.slice(i * DA5_DIR_R02.chunk, (i + 1) * DA5_DIR_R02.chunk);
      props.setProperties(chunks);
      for (const key of Object.keys(chunks)) if (props.getProperty(key) !== chunks[key]) throw new Error('DA5_DIRECTORY_SNAPSHOT_WRITE');
      const meta = JSON.stringify({ v: 1, day, n, size: raw.length, sha256: da5DirectoryDigest_(raw) });
      props.setProperty(DA5_DIR_R02.prefix + 'META', meta);
      if (props.getProperty(DA5_DIR_R02.prefix + 'META') !== meta) throw new Error('DA5_DIRECTORY_SNAPSHOT_WRITE');
    }

    // [14/21] SangLocThiTruong.gs:722-750 (R02)
    function da5LoadDirectoryR02_(props, day) {
      const metaRaw = props.getProperty(DA5_DIR_R02.prefix + 'META');
      if (!metaRaw) return null;
      const meta = JSON.parse(metaRaw);
      if (meta.day !== day) return null;
      if (meta.v !== 1 || !Number.isInteger(meta.n) || meta.n < 1 || meta.n > DA5_DIR_R02.maxChunks ||
          !Number.isInteger(meta.size) || meta.size < 1 || meta.size > DA5_DIR_R02.chunk * meta.n ||
          !/^[a-f0-9]{64}$/.test(meta.sha256)) throw new Error('DA5_DIRECTORY_SNAPSHOT_META');
      let raw = '';
      for (let i = 0; i < meta.n; i++) {
        const chunk = props.getProperty(DA5_DIR_R02.prefix + i);
        if (typeof chunk !== 'string' || !chunk.length || chunk.length > DA5_DIR_R02.chunk) throw new Error('DA5_DIRECTORY_SNAPSHOT_CHUNK');
        raw += chunk;
      }
      if (raw.length !== meta.size || da5DirectoryDigest_(raw) !== meta.sha256) throw new Error('DA5_DIRECTORY_SNAPSHOT_HASH');
      const data = JSON.parse(raw);
      if (data.day !== day || !Array.isArray(data.items) || !Array.isArray(data.coverage) ||
          data.coverage.length !== DA5.boards.length ||
          !DA5.boards.every(b => data.coverage.filter(c => c.board === b && Number.isSafeInteger(c.count) && c.count >= 0 &&
            typeof c.status === 'string').length === 1)) throw new Error('DA5_DIRECTORY_SNAPSHOT_SCHEMA');
      const inventory = new Map();
      for (const row of data.items) {
        if (!Array.isArray(row) || row.length !== 3 || !(/^[A-Z][A-Z0-9]{2,13}$/).test(row[0]) ||
            ![0, 1, 2, 3].includes(row[1]) || ![0, 1].includes(row[2]) ||
            (row[1] === 3 && row[2] === 1) || inventory.has(row[0])) throw new Error('DA5_DIRECTORY_SNAPSHOT_IDENTITY');
        inventory.set(row[0], { symbol: row[0], board: DA5.boards.concat('AMBIGUOUS')[row[1]], equityEligible: row[2] === 1 });
      }
      return { inventory, coverage: data.coverage };
    }

    // [15/21] SangLocThiTruong.gs:752-763 (R02)
    function da5SessionReceiptR02_(state, collection) {
      const finished = new Set(state.finished);
      const outcomes = Object.entries(state.ohlcOutcomes || {}).filter(([symbol]) => finished.has(symbol)).map(([, status]) => status);
      const count = (status) => outcomes.filter(x => x === status).length;
      return {
        version: 1, day: state.day, run: state.run || '', runOrdinal: state.runs,
        requestAttempts: state.used, planned: (state.plan || []).length, finished: finished.size,
        fresh: count('PENDING'), stale: count('STALE'), missing: count('NO_DATA'),
        legacyOrUnclassifiedFinished: Math.max(0, finished.size - outcomes.length),
        invocation: {
          requests: collection.calls, attempted: collection.attempted, updated: collection.updated, stopReason: collection.stopReason,
          rateLimitObservations: collection.trace.responses
        },
        dailyQuotaStatus: 'DAILY_QUOTA_UNVERIFIED', scope: 'READBACK_CONFIRMED_CANDIDATE_PLAN_ONLY'
      };
    }

    // [16/21] SangLocThiTruong.gs:1142-1146
    function daScanState_(props, day) {
      const state = JSON.parse(props.getProperty('DA5_SCAN_CHECKPOINT') || 'null');
      if (state && state.day === day) return state;
      return { day, runs: 0, used: 0, done: props.getProperty('DA5_SSI_SCAN_DAY') === day, finished: [], saved: [] };
    }

    // [17/21] SangLocThiTruong.gs:1147-1149
    function daScanPersist_(state) {
      PropertiesService.getScriptProperties().setProperty('DA5_SCAN_CHECKPOINT', JSON.stringify(state));
    }

    // [18/21] SangLocThiTruong.gs:1150-1152
    function daScanCanResume_(state) {
      return !state.done && state.runs < 2 && state.used < DA5.maxCandidateFetches;
    }

    // [19/21] SangLocThiTruong.gs:409-553 (R02 patched)
    function da5CollectCandidates_(inventory, watchlist, prices, finance, day, token, cache, state) {
      let remaining = DA5.maxCandidateFetches - state.used;
      let allowed = true;
      let calls = 0;
      let attempted = 0;
      let updated = 0;
      let freshCount = 0, staleCount = 0, missingCount = 0;
      let stopReason = 'NONE';
      const started = Date.now();
      const window = ssiDateWindow_(new Date(), 45);
      if (!state.plan) {
        state.plan = da5SelectMarketSymbols_(inventory, watchlist, prices, finance, cache.entries, day).map(symbol => ({ symbol, board: inventory.get(symbol).board }));
        daScanPersist_(state);
      }
      if (state.plan.some(x => !inventory.has(x.symbol) || inventory.get(x.symbol).board !== x.board)) throw new Error('DA5_PLAN_DIRECTORY_CONFLICT');
      const selected = state.plan.map(x => x.symbol).filter(symbol => !watchlist.includes(symbol) && !state.finished.includes(symbol));
      const trace = { day, run: (state.run || (state.run = Utilities.getUuid())), selected: selected.map(symbol => ({ symbol, board: inventory.get(symbol).board, prior: cache.entries.has(symbol) })), requested: [], received: [], responses: [], saved: state.saved };
      Logger.log('V621_SELECTED ' + JSON.stringify(trace));
      for (const symbol of selected) {
        if (!allowed || remaining < 1) break;
        attempted++;
        const board = inventory.get(symbol).board;
        const previous = cache.entries.get(symbol);
        if (previous && previous.board !== board) {
          stopReason = 'CACHE_EXCHANGE_CONFLICT'; allowed = false; break;
        }
        const recovered = previous?.attempt === day && previous.board === board &&
          ['PENDING', 'STALE', 'NO_DATA'].includes(previous.status);
        if (recovered && previous.status === 'PENDING' && (!previous.saved?.startsWith(day) || !previous.quotes?.some(q => q.day === day))) {
          stopReason = 'CACHE_RECEIPT_INCONSISTENT'; allowed = false; break;
        }
        if (recovered || (previous?.attempt === day && previous.quotes?.length && previous.saved?.startsWith(day))) {
          const history = da5Price_(prices.get(symbol) || [], day, true);
          const stage = (recovered && previous.status !== 'PENDING') || history.last?.day !== day ? 'NO_SESSION_PRICE' : history.medianVolume == null ? 'INSUFFICIENT_HISTORY' : history.medianVolume < DA5.minVolume ? 'LOW_VOLUME' : 'RESEARCH_QUEUE';
          trace.saved.push({ symbol, board, stage, asOf: history.last?.day || '', medianVolume: history.medianVolume ?? null, verification: history.last?.status || '', url: history.last?.url || '' });
          state.published = false;
          if (previous.board === board && ['PENDING', 'STALE', 'NO_DATA'].includes(previous.status)) {
            state.ohlcOutcomes = state.ohlcOutcomes || {};
            state.ohlcOutcomes[symbol] = previous.status;
          }
          state.finished.push(symbol);
          daScanPersist_(state);
          continue;
        }
        const stamp = daNow_() + ' +07:00';
        let quotes = previous?.quotes || [];
        let saved = previous?.saved || '';
        let status = 'SOURCE_ERROR';
        try {
          const result = ssiGetOhlc_(symbol, token, window, response => {
            const headers = response.getAllHeaders();
            const key = Object.keys(headers).find(name => name.toLowerCase() === 'x-ratelimit-remaining');
            const code = response.getResponseCode();
            const header = (name) => {
              const k = Object.keys(headers).find(x => x.toLowerCase() === name);
              return k ? String(headers[k]).trim() : '';
            };
            const integerHeader = (raw) => /^\d+$/.test(raw) && Number.isSafeInteger(Number(raw)) ? Number(raw) : null;
            const raw = key ? String(headers[key]).trim() : '';
            const quota = integerHeader(raw);
            const quotaLimit = integerHeader(header('x-ratelimit-limit'));
            const resetRaw = header('x-ratelimit-reset');
            const quotaResetRaw = resetRaw && resetRaw.length <= 80 && /^[A-Za-z0-9 ,.:+\/-]+$/.test(resetRaw) ? resetRaw : null;
            stopReason = code === 429 ? 'HTTP_429' : code !== 200 ? 'HTTP_' + code :
              !key ? 'QUOTA_HEADER_MISSING' : quota === null ? 'QUOTA_HEADER_INVALID' : quota === 0 ? 'QUOTA_REMAINING_ZERO' : remaining <= 0 ? 'TASK_BUDGET_EXHAUSTED' : 'NONE';
            trace.responses.push({ symbol, board, http: code, quotaLimit, quotaRemaining: quota, quotaResetRaw, stopReason });
            if (!key || quota === null || quota === 0 || code === 429 || (code >= 400 && code < 500)) { state.done = true; daScanPersist_(state); }
            allowed = stopReason === 'NONE';
            return allowed;
          }, (event, page, http) => {
            if (event === 'REQUEST_ATTEMPTED') {
              if (state.used >= DA5.maxCandidateFetches) throw new Error('DA5_DAILY_LIMIT');
              state.used++;
              daScanPersist_(state);
              calls++;
              remaining--;
              trace.requested.push({ symbol, board, page });
            }
            Logger.log(event + ' ' + JSON.stringify({ run: trace.run, day, symbol, board, page, http, error: event === 'HTTP_RESPONSE' && http === null ? 'NO_RESPONSE' : undefined }));
          });
          const returned = [...new Set(result.candles.map(bar => String(bar.symbol || '').trim().toUpperCase()))];
          Logger.log('RECEIVED ' + JSON.stringify({ run: trace.run, symbol, returned, bars: result.candles.length, match: returned.length === 1 && returned[0] === symbol }));
          const fresh = ssiRows_(result.candles, symbol, window, stamp).map(({ cells: r }) => ({
            id: String(r[0]), day: daAiDate_(r[1]), close: daAiNumber_(r[8]),
            volume: daAiNumber_(r[9]), source: String(r[12]), url: String(r[13]),
            retrieved: stamp, status: String(r[16]).trim().toUpperCase()
          }));
          if (fresh.length) trace.received.push({ symbol: result.candles[0].symbol, count: fresh.length });
          if (fresh.length) {
            quotes = fresh.slice(-45);
            saved = stamp;
            da5MergeMarketQuotes_(prices, symbol, quotes);
            updated++;
          }
          status = fresh.some(r => r.day === day) ? 'PENDING' : fresh.length ? 'STALE' : 'NO_DATA';
        } catch (error) {
          if (error && /^DA_FIXTURE_/.test(String(error.message || ''))) throw error;
          if (stopReason === 'NONE') stopReason = 'TRANSPORT_OR_PARSER_ERROR';
          Logger.log('DA5_CANDIDATE_OHLC_UNAVAILABLE ' + symbol + ' ' + stopReason);
          allowed = false;
        }
        if (status === 'SOURCE_ERROR') break;
        const row = [symbol, board, day, saved, status, JSON.stringify(quotes)];
        const rowIndex = previous ? previous.row : cache.sheet.getLastRow() + 1;
        if (previous) cache.sheet.getRange(rowIndex, 1, 1, row.length).setValues([row]);
        else cache.sheet.appendRow(row);
        SpreadsheetApp.flush();
        const readback = cache.sheet.getRange(rowIndex, 1, 1, row.length).getValues()[0];
        if (String(readback[0]) !== symbol || String(readback[1]) !== board || daAiDate_(readback[2]) !== day ||
            String(readback[4]) !== status || String(readback[5]) !== row[5]) {
          throw new Error('DA5_OHLC_READBACK_MISMATCH');
        }
        state.ohlcOutcomes = state.ohlcOutcomes || {};
        state.ohlcOutcomes[symbol] = status;
        if (status === 'PENDING') freshCount++;
        else if (status === 'STALE') staleCount++;
        else missingCount++;
        if (saved === stamp && status !== 'SOURCE_ERROR') {
          const history = da5Price_(prices.get(symbol) || [], day, true);
          const stage = history.last?.day !== day ? 'NO_SESSION_PRICE' : history.medianVolume == null ? 'INSUFFICIENT_HISTORY' : history.medianVolume < DA5.minVolume ? 'LOW_VOLUME' : 'RESEARCH_QUEUE';
          trace.saved.push({ symbol, board, stage, asOf: history.last?.day || '', medianVolume: history.medianVolume ?? null, verification: history.last?.status || '', url: history.last?.url || '' });
        }
        state.published = false;
        state.finished.push(symbol);
        daScanPersist_(state);
      }
      if (selected.every(symbol => state.finished.includes(symbol))) state.done = true;
      const collection = {
        trace, calls, attempted, updated, planned: selected.length, stopped: !allowed,
        freshCount, staleCount, missingCount, stopReason, runtimeMs: Date.now() - started,
        dailyQuotaStatus: 'DAILY_QUOTA_UNVERIFIED'
      };
      const receipt = da5SessionReceiptR02_(state, collection);
      state.ohlcReceipts = state.ohlcReceipts || {};
      state.ohlcReceipts[String(state.runs)] = receipt;
      state.published = false;
      collection.sessionReceipts = Object.values(state.ohlcReceipts);
      daScanPersist_(state);
      Logger.log('V621_TRACE ' + JSON.stringify(trace));
      Logger.log('DA5_OHLC_SESSION_R02 ' + JSON.stringify(receipt));
      return collection;
    }

    // [20/21] SangLocThiTruong.gs:622-696 (R02 patched)
    function da5StoreScan_(sheet, day, snapshot) {
      const generatedAt = daNow_() + ' +07:00';
      const key = 'SCAN:' + day;
      const count = sheet.getLastRow() - 1;
      const existingIds = count > 0 ? sheet.getRange(2, 1, count, 1).getDisplayValues().map(row => row[0]) : [];
      const ids = new Set(existingIds);
      const toStore = [];
      function checkReceiptRow(index, id, details) {
        const row = sheet.getRange(index, 1, 1, DA5.columns.length).getValues()[0];
        if (row[0] !== id || daAiDate_(row[1]) !== day || row[3] !== 'OHLC_RUN' || row[4] !== '' || row[5] !== '' || row[6] !== 'PARTIAL' || row[8] !== details)
          throw new Error('DA5_OHLC_RUN_READBACK_MISMATCH');
      }
      function add(kind, symbol, exchange, status, url, details) {
        const id = [key, kind, symbol].join(':');
        if (!ids.has(id)) toStore.push([id, day, generatedAt, kind, symbol, exchange, status, url, JSON.stringify(details)]);
        ids.add(id);
      }
      for (const board of snapshot.coverage) {
        add('DIRECTORY', board.board, board.board, board.status, DA5.directorySource, board);
      }
      for (const item of snapshot.watch) {
        add('WATCH', item.symbol, '', item.status, item.last?.url || '', item);
      }
      for (const index of snapshot.indices) {
        add('INDEX', index.indexCode, '', index.verification, index.sourceUrl, index);
      }
      for (const item of snapshot.candidates) {
        add('CANDIDATE', item.symbol, item.board, 'RESEARCH_ONLY', item.history.last.url, item);
      }
      for (const item of snapshot.derivedFinance || []) {
        add('FINANCE_TTM', item.symbol, '', item.status, item.url, item);
      }
      for (const item of snapshot.prices || []) {
        add('PRICE_INPUT', item.symbol, item.board, item.status, item.url, item);
      }
      for (const item of snapshot.collection?.trace?.saved || []) {
        add('PREFILTER', item.symbol, item.board, item.stage, item.url, item);
        if (item.stage === 'RESEARCH_QUEUE') add('FINANCE_RESEARCH', item.symbol, item.board, 'QUEUED', item.url, { ...item, attempts: 0, run: snapshot.collection.trace.run });
      }
      for (const receipt of snapshot.collection?.sessionReceipts || []) {
        if (receipt.day !== day || ![1, 2].includes(receipt.runOrdinal)) throw new Error('DA5_OHLC_RECEIPT_INVALID');
        const id = [key, 'OHLC_RUN', receipt.runOrdinal].join(':');
        const details = JSON.stringify(receipt);
        if (!ids.has(id)) toStore.push([id, day, generatedAt, 'OHLC_RUN', '', '', 'PARTIAL', DA5.directorySource, details]);
        else {
          const i = existingIds.indexOf(id);
          if (i < 0 || existingIds.lastIndexOf(id) !== i) throw new Error('DA5_OHLC_RUN_DUPLICATE');
          checkReceiptRow(i + 2, id, details);
        }
        ids.add(id);
      }
      if (!snapshot.scanOnly) add('SUMMARY', '', '', snapshot.status, DA5.directorySource, {
        covered: snapshot.covered, scored: snapshot.scored, financeCount: snapshot.financeCount,
        outside: snapshot.outside, apiCalls: snapshot.apiCalls, watchCount: snapshot.watch.length,
        collection: snapshot.collection || {}, financeDerived: snapshot.derivedFinance?.length || 0,
        rejections: snapshot.rejections, geminiStatus: snapshot.geminiStatus || 'NOT_EVALUATED',
        picked: snapshot.candidates.map(item => item.symbol)
      });
      if (toStore.length) {
        const start = sheet.getLastRow() + 1;
        const needed = start + toStore.length - 1 - sheet.getMaxRows();
        if (needed > 0) sheet.insertRowsAfter(sheet.getMaxRows(), needed);
        sheet.getRange(start, 1, toStore.length, DA5.columns.length).setValues(toStore);
        if (snapshot.collection?.trace) {
          SpreadsheetApp.flush();
          const idsWritten = sheet.getRange(start, 1, toStore.length, 1).getDisplayValues().flat();
          toStore.forEach((row, i) => {
            if (row[3] === 'OHLC_RUN') checkReceiptRow(start + i, row[0], row[8]);
            if (idsWritten[i] === row[0] && ['PREFILTER', 'FINANCE_RESEARCH'].includes(row[3])) {
              Logger.log((row[3] === 'PREFILTER' ? 'PREFILTER' : 'FINANCE_QUEUED') + ' ' + JSON.stringify({ run: snapshot.collection.trace.run, id: row[0], status: row[6] }));
            }
          });
        }
      }
    }

    // [21/21] SangLocThiTruong.gs:765-869 (R02 patched)
    function da5Snapshot_(day, scanOnly = false) {
      const watchlist = da5Watchlist_();
      const prices = da5MarketRows_();
      const watch = da5WatchSnapshot_(watchlist, prices, day);
      const finance = da5Finance_(day);
      let derived = new Map();
      try {
        derived = da5EvidenceTtm_(day);
        for (const [symbol, fact] of derived) {
          if (finance.has(symbol)) continue;
          if (fact.eps > 0) finance.set(symbol, fact);
        }
      } catch (error) {
        Logger.log('DA5_FINANCE_EVIDENCE_UNAVAILABLE');
      }
      const indices = daIndexReadForDay_(day);
      const observedSession = indices.length > 0 || [...prices.values()].some(rows => rows.some(row => row.day === day));
      let directory = { inventory: new Map(), coverage: DA5.boards.map(board => ({ board, status: 'NO_SAME_DAY_SOURCE', count: 0 })) };
      let collection = { calls: 0, attempted: 0, updated: 0, planned: 0, stopped: false };
      const props = PropertiesService.getScriptProperties();
      const state = daScanState_(props, day);
      let directoryRestored = false, directoryBlocked = false;
      if (observedSession && state.directoryAttempted) {
        try {
          const restored = da5LoadDirectoryR02_(props, day);
          if (restored) { directory = restored; directoryRestored = true; }
          else if (state.directorySnapshotVersion === 1) throw new Error('DA5_DIRECTORY_SNAPSHOT_MISSING');
          else if (state.plan) {
            directory.inventory = new Map(state.plan.map(x => [x.symbol, { ...x, equityEligible: true }]));
            directory.coverage = DA5.boards.map(board => ({ board, status: 'LEGACY_PLAN_ONLY', count: 0 }));
          }
        } catch (error) {
          directoryBlocked = true;
          telemetry.directoryRestoreError = String(error && error.message ? error.message : error);
          directory.coverage = DA5.boards.map(board => ({ board, status: 'DIRECTORY_SNAPSHOT_NEEDS_REVIEW', count: 0 }));
          Logger.log('DA5_DIRECTORY_SNAPSHOT_NEEDS_REVIEW');
        }
      }
      const canFetch = !directoryBlocked && daScanCanResume_(state);
      if (observedSession && !canFetch && !directoryRestored && !directoryBlocked && !state.plan) {
        directory.coverage = DA5.boards.map(board => ({ board, status: 'SKIPPED_ALREADY_ATTEMPTED', count: 0 }));
      }
      if (observedSession && canFetch) {
        state.runs++;
        daScanPersist_(state);
        props.setProperty('DA5_SSI_SCAN_DAY', day);
        try {
          const token = ssiGetToken_();
          if (!state.directoryAttempted) {
            state.directoryAttempted = true;
            state.directorySnapshotVersion = 1;
            daScanPersist_(state);
            directory = da5Directory_(token);
            da5PersistDirectoryR02_(props, day, directory);
            directory = da5LoadDirectoryR02_(props, day);
          } else if (state.plan && !directoryRestored && !directory.inventory.size) {
            directory.inventory = new Map(state.plan.map(x => [x.symbol, { ...x, equityEligible: true }]));
            directory.coverage = DA5.boards.map(board => ({ board, status: 'LEGACY_PLAN_ONLY', count: 0 }));
          }
          try {
            const cache = da5OpenPriceCache_(prices, true, directory.inventory);
            collection = da5CollectCandidates_(directory.inventory, watchlist, prices, finance, day, token, cache, state);
          } catch (error) {
            if (error && /^DA_FIXTURE_/.test(String(error.message || ''))) throw error;
            Logger.log('DA5_OHLC_CACHE_UNAVAILABLE');
            collection.stopped = true;
          }
        } catch (error) {
          if (error && /^DA_FIXTURE_/.test(String(error.message || ''))) throw error;
          Logger.log('DA5_DIRECTORY_UNAVAILABLE');
          if (state.directorySnapshotVersion === 1 && !directoryRestored) directory.inventory = new Map();
          if (!directoryRestored) directory.coverage = DA5.boards.map(board => ({ board, status: 'SOURCE_ERROR', count: 0 }));
        }
      }
      if (observedSession && !canFetch && directory.inventory.size) {
        try { da5OpenPriceCache_(prices, false, directory.inventory); }
        catch (error) {
          if (error && /^DA_FIXTURE_/.test(String(error.message || ''))) throw error;
          Logger.log('DA5_OHLC_CACHE_UNAVAILABLE'); directory.inventory = new Map();
        }
      }
      if (scanOnly) return { scanOnly: true, watch: [], indices: [], coverage: [], candidates: [], collection, status: observedSession ? 'PARTIAL' : 'NO_SAME_DAY_SOURCE' };
      const ranking = da5Rank_(directory.inventory, watchlist, prices, finance, day);
      const candidates = ranking.picked.map(item => ({
        ...item, review: da5GeminiReview_(item, day, props),
        condition: 'Đối chiếu giá không điều chỉnh và EPS TTM. Xác nhận báo giá lô lẻ, phí mua/bán và thuế trước khi cân nhắc.',
        risks: 'Rủi ro dữ liệu điều chỉnh, chênh lệch lô lẻ, thanh khoản và định giá. Không có đảm bảo khớp hoặc giới hạn được lỗ.'
      }));
      return {
        watch, indices, candidates, apiCalls: collection.calls, collection, coverage: directory.coverage,
        rejections: ranking.evaluated.reduce((counts, item) => {
          const reason = !item.equityEligible ? 'NON_EQUITY_OR_UNKNOWN' : !item.history.sma20 ? 'MISSING_CURRENT_20_SESSIONS' : !item.history.qualified ? 'PRICE_OR_VOLUME' : !item.fact ? 'MISSING_EPS' : !item.eligible ? 'VALUATION' : 'PASSED';
          counts[reason] = (counts[reason] || 0) + 1;
          return counts;
        }, {}),
        derivedFinance: [...derived].map(([symbol, item]) => ({ symbol, ...item })),
        geminiStatus: !candidates.length ?
          (da5GeminiQuota_(day, props) ? 'SKIPPED_NO_QUALIFIED_CANDIDATES' : 'SKIPPED_NO_QUALIFIED_CANDIDATES; FREE_QUOTA_UNVERIFIED') :
          [...new Set(candidates.map(item => item.review.status))].join(','),
        covered: directory.inventory.size, outside: ranking.evaluated.length,
        prices: ranking.evaluated.filter(item => item.history.last?.day === day).map(item => ({
          symbol: item.symbol, board: item.board, ...item.history.last,
          priceQualified: item.history.qualified, medianVolume: item.history.medianVolume ?? null,
          sma20: item.history.sma20 ?? null, finance: item.fact ?? null, pe: item.pe
        })),
        scored: ranking.evaluated.filter(item => Number.isFinite(item.history.sma20) && item.fact).length,
        financeCount: ranking.evaluated.filter(item => item.fact).length,
        status: observedSession ? 'PARTIAL' : 'NO_SAME_DAY_SOURCE'
      };
    }

    // =========================================================================
    // B02/B03 SYNTHETIC ADAPTERS (reused from test_r02.cjs, 15 symbols)
    // =========================================================================

    function daNow_() { return cfg.fixedNow; }
    function da5Watchlist_() { return []; }
    function da5MarketRows_() { return new Map(); }
    function da5WatchSnapshot_() { return []; }
    function da5Finance_() { return new Map(); }
    function da5EvidenceTtm_() { return new Map(); }
    function daIndexReadForDay_() {
      return [{ indexCode: 'VNINDEX', verification: 'PENDING', sourceUrl: 'https://example.invalid' }];
    }
    function da5GeminiQuota_() { return 0; }
    function da5GeminiReview_() {
      telemetry.blockedGeminiCalls++;
      throw new Error('DA_FIXTURE_GEMINI_BLOCKED');
    }
    function daAiRequest_() {
      telemetry.blockedGeminiCalls++;
      throw new Error('DA_FIXTURE_GEMINI_BLOCKED');
    }
    function da5Directory_() {
      telemetry.syntheticDirCalls++;
      return makeSyntheticDirectory_(DA5.boards, cfg.directorySize);
    }
    function ssiGetToken_() {
      telemetry.syntheticAuthCalls++;
      return 'SYNTHETIC_FIXTURE_TOKEN_NO_AUTH';
    }
    function da5DataSheet_(name, columns, create) {
      telemetry.dataSheetCreateFlags.push(Boolean(create));
      if (name !== 'Market_Scan_OHLC') {
        throw new Error('DA_FIXTURE_UNEXPECTED_SHEET_NAME: ' + name);
      }
      return env.cacheAdapter;
    }
    function ssiDateWindow_() { return { cutoffDate: cfg.day }; }
    function ssiRows_(candles, symbol) {
      return candles.map(function(x) {
        const cells = [];
        cells[0] = symbol + x.day;
        cells[1] = x.day;
        cells[8] = 10000;
        cells[9] = 100000;
        cells[12] = 'SSI';
        cells[13] = 'https://example.invalid';
        cells[16] = 'PENDING';
        return { cells: cells };
      });
    }
    function ssiGetOhlc_(symbol, token, window, allow, observe) {
      if (cfg.simulateUnexpectedNetwork) {
        UrlFetchApp.fetch('https://api.ssi.com.vn/api/v3/data/ohlc?symbol=' + symbol);
      }
      transportState.totalOhlcCalls++;
      telemetry.syntheticOhlcCalls++;
      const callNum = transportState.totalOhlcCalls;
      observe('REQUEST_ATTEMPTED', 1, null);
      const code = cfg.failAtCall === callNum ? 503 : 200;
      observe('HTTP_RESPONSE', 1, code);
      allow({
        getAllHeaders: function() {
          return {
            'X-RateLimit-Remaining': '100',
            'x-ratelimit-limit': '120',
            'X-RATELIMIT-RESET': cfg.badReset ? 'bad\nreset' : '1798111200'
          };
        },
        getResponseCode: function() { return code; }
      });
      if (code !== 200) throw new Error('fixture 503');
      const staleDay = '2026-12-23';
      return {
        candles: cfg.emptyAtCall === callNum
          ? []
          : [{ symbol: symbol, day: cfg.staleAtCall === callNum ? staleDay : cfg.day }]
      };
    }

    return {
      DA: DA,
      DA5: DA5,
      DA5_PRICE_COLUMNS: DA5_PRICE_COLUMNS,
      DA5_DIR_R02: DA5_DIR_R02,
      daAiDate_: daAiDate_,
      daAiNumber_: daAiNumber_,
      da5DirectoryDigest_: da5DirectoryDigest_,
      da5PersistDirectoryR02_: da5PersistDirectoryR02_,
      da5LoadDirectoryR02_: da5LoadDirectoryR02_,
      daScanState_: daScanState_,
      daScanPersist_: daScanPersist_,
      daScanCanResume_: daScanCanResume_,
      da5OpenPriceCache_: da5OpenPriceCache_,
      da5CollectCandidates_: da5CollectCandidates_,
      da5StoreScan_: da5StoreScan_,
      da5Snapshot_: da5Snapshot_,
      // Expose blockers for direct fail-closed verification in offline tests
      _blocked: {
        UrlFetchApp: UrlFetchApp,
        MailApp: MailApp,
        ScriptApp: ScriptApp,
        Drive: Drive,
        da5GeminiReview_: da5GeminiReview_,
        daAiRequest_: daAiRequest_
      }
    };
  }

  function makeTelemetry_() {
    return {
      logs: [],
      propertyWrites: [],
      blockedPropertyAccesses: [],
      sheetWrites: [],
      blockedSheetMutations: [],
      flushCalls: 0,
      syntheticDirCalls: 0,
      syntheticAuthCalls: 0,
      syntheticOhlcCalls: 0,
      dataSheetCreateFlags: [],
      unexpectedNetworkCalls: 0,
      blockedGeminiCalls: 0,
      directoryRestoreError: null
    };
  }

  function verifyScratchHeaders_(adapter, expectedHeaders, label) {
    const row1 = adapter.getRange(1, 1, 1, expectedHeaders.length).getDisplayValues()[0];
    for (let i = 0; i < expectedHeaders.length; i++) {
      if (row1[i] !== expectedHeaders[i]) {
        throw new Error('DA_FIXTURE_SCRATCH_SCHEMA_MISMATCH: ' + label + ' col ' + (i + 1));
      }
    }
  }

  function verifyOwnershipRecord_(rawProps, cfg, mode) {
    const ownerKey = cfg.namespace + OWNERSHIP_SUFFIX;
    const raw = rawProps.getProperty(ownerKey);
    if (!raw) {
      throw new Error(
        (mode === 'ROLLBACK' ? 'DA_FIXTURE_ROLLBACK_OWNERSHIP_DENIED' : 'DA_FIXTURE_OWNERSHIP_INVALID') +
        ': missing ownership marker ' + ownerKey
      );
    }
    let owner;
    try {
      owner = JSON.parse(raw);
    } catch (e) {
      throw new Error(
        (mode === 'ROLLBACK' ? 'DA_FIXTURE_ROLLBACK_OWNERSHIP_DENIED' : 'DA_FIXTURE_OWNERSHIP_INVALID') +
        ': malformed ownership marker'
      );
    }
    const prefix = mode === 'ROLLBACK' ? 'DA_FIXTURE_ROLLBACK_OWNERSHIP_DENIED' : 'DA_FIXTURE_OWNERSHIP_INVALID';
    if (!owner ||
        owner.taskId !== TASK_ID ||
        owner.ownerGuard !== OWNER_GUARD ||
        owner.namespace !== cfg.namespace) {
      throw new Error(prefix + ': identity mismatch');
    }
    if (mode === 'RESUME' && owner.day !== cfg.day) {
      throw new Error('DA_FIXTURE_WRONG_DAY: ownership day=' + owner.day + ' != requested day=' + cfg.day);
    }
    const sb = owner.scratchBinding;
    const cur = cfg.scratchBinding;
    const sameSpec = function(a, b) {
      return a && b &&
        a.sheetName === b.sheetName &&
        a.startRow === b.startRow &&
        a.startCol === b.startCol &&
        a.maxRows === b.maxRows &&
        a.numCols === b.numCols;
    };
    if (!sb || !sameSpec(sb.cache, cur.cache) || !sameSpec(sb.scan, cur.scan)) {
      throw new Error(prefix + ': scratchBinding mismatch');
    }
    return owner;
  }

  /**
   * Read-only preflight check (zero writes, zero network).
   */
  function preflight(configOverride) {
    const cfg = mergeConfig_(configOverride);
    const host = resolveHostServices_(cfg);
    const rawProps = host.PropertiesService.getScriptProperties();
    const store = measurePropertiesStore_(rawProps);
    const existingNsKeys = store.keys.filter(function(k) { return k.startsWith(cfg.namespace); });
    const pb = cfg.propertiesBudget;
    const effectiveLimit = pb.maxStoreBytes - pb.safetyMarginBytes;
    const remainingBytes = effectiveLimit - store.totalBytes;
    const capacityOk = remainingBytes >= pb.projectedFixtureBytes;

    const telemetry = makeTelemetry_();
    const book = resolveAuthorizedSpreadsheet_(host.SpreadsheetApp, cfg);
    let cacheNonEmpty = null, scanNonEmpty = null, sheetError = null;
    try {
      const cacheAdapter = createBoundedScratchSheetAdapter_(book, cfg.scratchBinding.cache, 'cache', telemetry);
      const scanAdapter = createBoundedScratchSheetAdapter_(book, cfg.scratchBinding.scan, 'scan', telemetry);
      cacheNonEmpty = cacheAdapter._countNonEmptyCells();
      scanNonEmpty = scanAdapter._countNonEmptyCells();
    } catch (e) {
      sheetError = String(e && e.message ? e.message : e);
    }

    const blockers = [];
    if (existingNsKeys.length > 0) blockers.push('DA_FIXTURE_NAMESPACE_COLLISION');
    if (!capacityOk) blockers.push('DA_FIXTURE_INSUFFICIENT_CAPACITY');
    if (sheetError) blockers.push(sheetError);
    if (cacheNonEmpty !== null && cacheNonEmpty > 0) blockers.push('DA_FIXTURE_SCRATCH_RANGE_COLLISION:cache');
    if (scanNonEmpty !== null && scanNonEmpty > 0) blockers.push('DA_FIXTURE_SCRATCH_RANGE_COLLISION:scan');

    const report = {
      ok: blockers.length === 0,
      taskId: TASK_ID,
      phase: 'PREFLIGHT',
      namespace: cfg.namespace,
      day: cfg.day,
      properties: {
        existingKeyCount: store.keys.length,
        existingBytes: store.totalBytes,
        effectiveLimitBytes: effectiveLimit,
        remainingBytes: remainingBytes,
        projectedFixtureBytes: pb.projectedFixtureBytes,
        capacityOk: capacityOk,
        collidingNamespaceKeys: existingNsKeys
      },
      sheets: {
        cacheSpec: cfg.scratchBinding.cache,
        scanSpec: cfg.scratchBinding.scan,
        cacheNonEmptyCells: cacheNonEmpty,
        scanNonEmptyCells: scanNonEmpty,
        sheetError: sheetError
      },
      blockers: blockers,
      writesPerformed: 0,
      networkCalls: 0
    };
    host.Logger.log('DA_A2_R02_PREFLIGHT ' + JSON.stringify(report));
    return report;
  }

  /**
   * Independent GAS Entrypoint #1: persist (Invocation 1).
   */
  function persist(configOverride) {
    const cfg = mergeConfig_(configOverride);
    const host = resolveHostServices_(cfg);
    const rawProps = host.PropertiesService.getScriptProperties();

    // 1. Fail-closed preflight before ANY mutation
    const store = measurePropertiesStore_(rawProps);
    const existingNsKeys = store.keys.filter(function(k) { return k.startsWith(cfg.namespace); });
    if (existingNsKeys.length > 0) {
      throw new Error('DA_FIXTURE_NAMESPACE_COLLISION: existing keys under ' + cfg.namespace + ' (' + existingNsKeys.join(',') + ')');
    }
    const pb = cfg.propertiesBudget;
    const effectiveLimit = pb.maxStoreBytes - pb.safetyMarginBytes;
    if (store.totalBytes + pb.projectedFixtureBytes > effectiveLimit) {
      throw new Error(
        'DA_FIXTURE_INSUFFICIENT_CAPACITY: existing=' + store.totalBytes +
        ' + projected=' + pb.projectedFixtureBytes + ' > effectiveLimit=' + effectiveLimit
      );
    }

    const telemetry = makeTelemetry_();
    const book = resolveAuthorizedSpreadsheet_(host.SpreadsheetApp, cfg);
    const cacheAdapter = createBoundedScratchSheetAdapter_(book, cfg.scratchBinding.cache, 'cache', telemetry);
    const scanAdapter = createBoundedScratchSheetAdapter_(book, cfg.scratchBinding.scan, 'scan', telemetry);

    if (cacheAdapter._countNonEmptyCells() > 0) {
      throw new Error('DA_FIXTURE_SCRATCH_RANGE_COLLISION: cache range is not empty');
    }
    if (scanAdapter._countNonEmptyCells() > 0) {
      throw new Error('DA_FIXTURE_SCRATCH_RANGE_COLLISION: scan range is not empty');
    }

    const isolatedProps = createIsolatedPropertiesAdapter_(rawProps, cfg, telemetry);

    // 2. Write ownership marker + readback BEFORE running R02 snapshot
    const ownerRecord = {
      taskId: TASK_ID,
      ownerGuard: OWNER_GUARD,
      namespace: cfg.namespace,
      day: cfg.day,
      runId: cfg.runId,
      scratchBinding: cfg.scratchBinding,
      stage: 'PERSIST_STARTED',
      createdAt: cfg.fixedNow
    };
    const ownerJson = JSON.stringify(ownerRecord);
    isolatedProps._setMeta(OWNERSHIP_SUFFIX, ownerJson);
    if (isolatedProps._getMeta(OWNERSHIP_SUFFIX) !== ownerJson) {
      throw new Error('DA_FIXTURE_OWNERSHIP_READBACK_MISMATCH');
    }

    // 3. Initialize headers strictly inside authorized scratch ranges (no insertSheet/insertRows)
    cacheAdapter.getRange(1, 1, 1, EXPECTED_PRICE_COLUMNS.length).setValues([EXPECTED_PRICE_COLUMNS.slice()]);
    scanAdapter.getRange(1, 1, 1, EXPECTED_SCAN_COLUMNS.length).setValues([EXPECTED_SCAN_COLUMNS.slice()]);
    if (host.SpreadsheetApp && typeof host.SpreadsheetApp.flush === 'function') {
      host.SpreadsheetApp.flush();
    }
    verifyScratchHeaders_(cacheAdapter, EXPECTED_PRICE_COLUMNS, 'cache');
    verifyScratchHeaders_(scanAdapter, EXPECTED_SCAN_COLUMNS, 'scan');

    // 4. Execute real R02 snapshot + storeScan in isolated runtime
    const transportState = { totalOhlcCalls: 0, totalDirCalls: 0, totalAuthCalls: 0 };
    const rt = buildIsolatedR02Runtime_({
      cfg: cfg,
      isolatedProps: isolatedProps,
      cacheAdapter: cacheAdapter,
      scanAdapter: scanAdapter,
      hostSpreadsheetApp: host.SpreadsheetApp,
      hostUtilities: host.Utilities,
      hostLogger: host.Logger,
      telemetry: telemetry,
      transportState: transportState
    });

    const snapshot = rt.da5Snapshot_(cfg.day, false);
    rt.da5StoreScan_(scanAdapter, cfg.day, snapshot);

    transportState.totalDirCalls += telemetry.syntheticDirCalls;
    transportState.totalAuthCalls += telemetry.syntheticAuthCalls;
    const transportJson = JSON.stringify(transportState);
    isolatedProps._setMeta(TRANSPORT_SUFFIX, transportJson);
    if (isolatedProps._getMeta(TRANSPORT_SUFFIX) !== transportJson) {
      throw new Error('DA_FIXTURE_TRANSPORT_READBACK_MISMATCH');
    }

    ownerRecord.stage = 'PERSIST_COMPLETED';
    const ownerDoneJson = JSON.stringify(ownerRecord);
    isolatedProps._setMeta(OWNERSHIP_SUFFIX, ownerDoneJson);
    if (isolatedProps._getMeta(OWNERSHIP_SUFFIX) !== ownerDoneJson) {
      throw new Error('DA_FIXTURE_OWNERSHIP_READBACK_MISMATCH');
    }

    const state = rt.daScanState_(isolatedProps, cfg.day);
    const dirMetaRaw = isolatedProps.getProperty('DA5_SCAN_DIRECTORY_R02_META');
    const dirMeta = dirMetaRaw ? JSON.parse(dirMetaRaw) : null;
    const restoredDir = rt.da5LoadDirectoryR02_(isolatedProps, cfg.day);
    const checkpointBytes = utf8ByteLength_(isolatedProps.getProperty('DA5_SCAN_CHECKPOINT') || '');

    const result = {
      ok: true,
      taskId: TASK_ID,
      phase: 'PERSIST',
      namespace: cfg.namespace,
      day: cfg.day,
      directory: {
        covered: snapshot.covered,
        readbackRecords: restoredDir ? restoredDir.inventory.size : 0,
        chunks: dirMeta ? dirMeta.n : 0,
        bytes: dirMeta ? dirMeta.size : 0,
        sha256: dirMeta ? dirMeta.sha256 : null
      },
      checkpoint: {
        runs: state.runs,
        used: state.used,
        done: state.done,
        planned: (state.plan || []).length,
        finished: state.finished.length,
        bytes: checkpointBytes,
        stopReason: snapshot.collection ? snapshot.collection.stopReason : null
      },
      sheets: {
        cacheRows: cacheAdapter.getLastRow(),
        scanRows: scanAdapter.getLastRow()
      },
      transport: {
        invocationDirCalls: telemetry.syntheticDirCalls,
        invocationAuthCalls: telemetry.syntheticAuthCalls,
        invocationOhlcCalls: telemetry.syntheticOhlcCalls,
        cumulativeOhlcCalls: transportState.totalOhlcCalls,
        unexpectedNetworkCalls: telemetry.unexpectedNetworkCalls,
        blockedGeminiCalls: telemetry.blockedGeminiCalls
      },
      snapshot: snapshot
    };
    host.Logger.log('DA_A2_R02_PERSIST_OK ' + JSON.stringify({
      phase: result.phase, directory: result.directory, checkpoint: result.checkpoint,
      sheets: result.sheets, transport: result.transport
    }));
    return result;
  }

  /**
   * Independent GAS Entrypoint #2: resume (Invocation 2).
   * Starts from a completely fresh runtime reading ONLY persisted Properties + scratch Sheets.
   */
  function resume(configOverride) {
    const cfg = mergeConfig_(configOverride);
    const host = resolveHostServices_(cfg);
    const rawProps = host.PropertiesService.getScriptProperties();

    // 1. Validate ownership marker + day binding (fail closed)
    const owner = verifyOwnershipRecord_(rawProps, cfg, 'RESUME');

    const telemetry = makeTelemetry_();
    const book = resolveAuthorizedSpreadsheet_(host.SpreadsheetApp, cfg);
    const cacheAdapter = createBoundedScratchSheetAdapter_(book, cfg.scratchBinding.cache, 'cache', telemetry);
    const scanAdapter = createBoundedScratchSheetAdapter_(book, cfg.scratchBinding.scan, 'scan', telemetry);
    verifyScratchHeaders_(cacheAdapter, EXPECTED_PRICE_COLUMNS, 'cache');
    verifyScratchHeaders_(scanAdapter, EXPECTED_SCAN_COLUMNS, 'scan');

    const isolatedProps = createIsolatedPropertiesAdapter_(rawProps, cfg, telemetry);
    const rawTransport = isolatedProps._getMeta(TRANSPORT_SUFFIX);
    if (!rawTransport) {
      throw new Error('DA_FIXTURE_TRANSPORT_STATE_MISSING');
    }
    const transportState = JSON.parse(rawTransport);

    const rt = buildIsolatedR02Runtime_({
      cfg: cfg,
      isolatedProps: isolatedProps,
      cacheAdapter: cacheAdapter,
      scanAdapter: scanAdapter,
      hostSpreadsheetApp: host.SpreadsheetApp,
      hostUtilities: host.Utilities,
      hostLogger: host.Logger,
      telemetry: telemetry,
      transportState: transportState
    });

    // 2. Run R02 resume (scanOnly = true)
    const resumedSnapshot = rt.da5Snapshot_(cfg.day, true);

    // If R02 blocked due to missing/tampered directory snapshot, verify zero OHLC/auth/dir calls and fail closed!
    if (telemetry.directoryRestoreError) {
      if (telemetry.syntheticOhlcCalls !== 0 || telemetry.syntheticAuthCalls !== 0 || telemetry.syntheticDirCalls !== 0) {
        throw new Error('DA_FIXTURE_INVARIANT_VIOLATION: calls occurred despite directory restore block');
      }
      throw new Error('DA_FIXTURE_RESUME_BLOCKED: ' + telemetry.directoryRestoreError);
    }

    rt.da5StoreScan_(scanAdapter, cfg.day, resumedSnapshot);

    // 3. Post-resume read-only non-scanOnly verification (must retain 2,269 directory, 0 new calls, create=false)
    const ohlcBeforePost = telemetry.syntheticOhlcCalls;
    const authBeforePost = telemetry.syntheticAuthCalls;
    const dirBeforePost = telemetry.syntheticDirCalls;
    const postSnapshot = rt.da5Snapshot_(cfg.day, false);
    if (telemetry.syntheticOhlcCalls !== ohlcBeforePost ||
        telemetry.syntheticAuthCalls !== authBeforePost ||
        telemetry.syntheticDirCalls !== dirBeforePost) {
      throw new Error('DA_FIXTURE_POST_RESUME_UNEXPECTED_COLLECTION');
    }

    transportState.totalDirCalls += telemetry.syntheticDirCalls;
    transportState.totalAuthCalls += telemetry.syntheticAuthCalls;
    const transportJson = JSON.stringify(transportState);
    isolatedProps._setMeta(TRANSPORT_SUFFIX, transportJson);

    owner.stage = 'RESUME_COMPLETED';
    isolatedProps._setMeta(OWNERSHIP_SUFFIX, JSON.stringify(owner));

    const state = rt.daScanState_(isolatedProps, cfg.day);
    const scanValues = scanAdapter.getRange(1, 1, scanAdapter.getLastRow(), EXPECTED_SCAN_COLUMNS.length).getValues();
    const ohlcRunRows = scanValues.filter(function(r) { return r[3] === 'OHLC_RUN'; });
    const summaryRows = scanValues.filter(function(r) { return r[3] === 'SUMMARY'; });
    const latestReceipt = ohlcRunRows.length ? JSON.parse(ohlcRunRows[ohlcRunRows.length - 1][8]) : null;
    const checkpointBytes = utf8ByteLength_(isolatedProps.getProperty('DA5_SCAN_CHECKPOINT') || '');

    const result = {
      ok: true,
      taskId: TASK_ID,
      phase: 'RESUME',
      namespace: cfg.namespace,
      day: cfg.day,
      directory: {
        restoredCount: postSnapshot.covered,
        invocationDirCalls: telemetry.syntheticDirCalls,
        cumulativeDirCalls: transportState.totalDirCalls
      },
      checkpoint: {
        runs: state.runs,
        used: state.used,
        done: state.done,
        planned: (state.plan || []).length,
        finished: state.finished.length,
        bytes: checkpointBytes
      },
      receipts: {
        ohlcRunRowCount: ohlcRunRows.length,
        summaryRowCount: summaryRows.length,
        latestReceipt: latestReceipt
      },
      sheets: {
        cacheRows: cacheAdapter.getLastRow(),
        scanRows: scanAdapter.getLastRow(),
        postResumeCreateFlag: telemetry.dataSheetCreateFlags[telemetry.dataSheetCreateFlags.length - 1]
      },
      transport: {
        invocationOhlcCalls: telemetry.syntheticOhlcCalls,
        cumulativeOhlcCalls: transportState.totalOhlcCalls,
        invocationAuthCalls: telemetry.syntheticAuthCalls,
        unexpectedNetworkCalls: telemetry.unexpectedNetworkCalls,
        blockedGeminiCalls: telemetry.blockedGeminiCalls
      }
    };
    host.Logger.log('DA_A2_R02_RESUME_OK ' + JSON.stringify(result));
    return result;
  }

  /**
   * Rollback entrypoint with strict ownership guard and mandatory Properties + Sheets readback.
   */
  function rollback(configOverride) {
    const cfg = mergeConfig_(configOverride);
    const host = resolveHostServices_(cfg);
    const rawProps = host.PropertiesService.getScriptProperties();

    // 1. Fail-closed ownership guard BEFORE deleting or clearing anything
    verifyOwnershipRecord_(rawProps, cfg, 'ROLLBACK');

    const telemetry = makeTelemetry_();
    const book = resolveAuthorizedSpreadsheet_(host.SpreadsheetApp, cfg);
    const cacheAdapter = createBoundedScratchSheetAdapter_(book, cfg.scratchBinding.cache, 'cache', telemetry);
    const scanAdapter = createBoundedScratchSheetAdapter_(book, cfg.scratchBinding.scan, 'scan', telemetry);

    // 2. Validate every key under cfg.namespace is a known fixture-owned key
    const storeBefore = measurePropertiesStore_(rawProps);
    const nsKeys = storeBefore.keys.filter(function(k) { return k.startsWith(cfg.namespace); });
    for (let i = 0; i < nsKeys.length; i++) {
      const suffix = nsKeys[i].slice(cfg.namespace.length);
      if (!isOwnedFixtureSuffix_(suffix)) {
        throw new Error('DA_FIXTURE_ROLLBACK_FOREIGN_KEY_IN_NAMESPACE: ' + nsKeys[i]);
      }
    }

    // 3. Clear ONLY bounded scratch ranges (no deleteRows, no whole-sheet clear)
    const clearedCacheCells = cacheAdapter._clearBoundedScratchRange();
    const clearedScanCells = scanAdapter._clearBoundedScratchRange();
    if (host.SpreadsheetApp && typeof host.SpreadsheetApp.flush === 'function') {
      host.SpreadsheetApp.flush();
    }

    // 4. Delete ONLY fixture-owned keys, deleting OWNERSHIP marker LAST for crash-safe resumability
    const ownerFullKey = cfg.namespace + OWNERSHIP_SUFFIX;
    const deletedKeys = [];
    for (let i = 0; i < nsKeys.length; i++) {
      if (nsKeys[i] === ownerFullKey) continue;
      rawProps.deleteProperty(nsKeys[i]);
      deletedKeys.push(nsKeys[i]);
    }
    rawProps.deleteProperty(ownerFullKey);
    deletedKeys.push(ownerFullKey);

    // 5. Mandatory Readback Verification (Properties + Sheets)
    const storeAfter = measurePropertiesStore_(rawProps);
    const remainingNsKeys = storeAfter.keys.filter(function(k) { return k.startsWith(cfg.namespace); });
    if (remainingNsKeys.length > 0) {
      throw new Error('DA_FIXTURE_ROLLBACK_PROPS_READBACK_FAILED: remaining=' + remainingNsKeys.join(','));
    }
    const remainingCacheCells = cacheAdapter._countNonEmptyCells();
    const remainingScanCells = scanAdapter._countNonEmptyCells();
    if (remainingCacheCells > 0 || remainingScanCells > 0) {
      throw new Error(
        'DA_FIXTURE_ROLLBACK_SHEET_READBACK_FAILED: cache=' + remainingCacheCells + ', scan=' + remainingScanCells
      );
    }

    const receipt = {
      ok: true,
      taskId: TASK_ID,
      phase: 'ROLLBACK',
      namespace: cfg.namespace,
      deletedPropertyKeys: deletedKeys,
      remainingNamespaceKeys: remainingNsKeys.length,
      clearedCells: {
        cache: clearedCacheCells,
        scan: clearedScanCells
      },
      remainingNonEmptyScratchCells: {
        cache: remainingCacheCells,
        scan: remainingScanCells
      },
      readbackConfirmed: true
    };
    host.Logger.log('DA_A2_R02_ROLLBACK_OK ' + JSON.stringify(receipt));
    return receipt;
  }

  return Object.freeze({
    preflight: preflight,
    persist: persist,
    resume: resume,
    rollback: rollback,
    _internal: Object.freeze({
      utf8ByteLength_: utf8ByteLength_,
      mergeConfig_: mergeConfig_,
      createIsolatedPropertiesAdapter_: createIsolatedPropertiesAdapter_,
      createBoundedScratchSheetAdapter_: createBoundedScratchSheetAdapter_,
      buildIsolatedR02Runtime_: buildIsolatedR02Runtime_,
      makeSyntheticDirectory_: makeSyntheticDirectory_,
      makeTelemetry_: makeTelemetry_,
      OWNERSHIP_SUFFIX: OWNERSHIP_SUFFIX,
      TRANSPORT_SUFFIX: TRANSPORT_SUFFIX
    })
  });
})();
