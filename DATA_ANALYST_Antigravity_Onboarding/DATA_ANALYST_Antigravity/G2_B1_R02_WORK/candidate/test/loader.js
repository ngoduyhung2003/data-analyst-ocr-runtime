'use strict';
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const crypto = require('node:crypto');

const ROOT = path.resolve(__dirname, '..');
const BASELINE_PATH = path.join(ROOT, 'baseline', 'BIntegrationSandbox.core.gs');
const ADAPTER_PATH = path.join(ROOT, 'src', 'G2B1Adapter.gs');
const PINNED_BASELINE_SHA256 = '0fd9df013f6e8027be1af6851def334f3e38e91fdf6c071bc2767e24a82928ed';

function sha256(buf) { return crypto.createHash('sha256').update(buf).digest('hex'); }

let loaded = false;
function load() {
  if (loaded) return;
  const base = fs.readFileSync(BASELINE_PATH);
  if (sha256(base) !== PINNED_BASELINE_SHA256) throw new Error('BASELINE_HASH_MISMATCH');
  vm.runInThisContext(base.toString('utf8'), {filename: BASELINE_PATH});
  vm.runInThisContext(fs.readFileSync(ADAPTER_PATH, 'utf8'), {filename: ADAPTER_PATH});
  loaded = true;
}

module.exports = {load, sha256, ROOT, BASELINE_PATH, ADAPTER_PATH, PINNED_BASELINE_SHA256};
