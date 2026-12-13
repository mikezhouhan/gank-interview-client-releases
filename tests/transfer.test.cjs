'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const { names, transfer } = require('../scripts/transfer.cjs');

function fixture(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'desktop-transfer-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const from = path.join(root, 'inputs');
  fs.mkdirSync(from);
  return {
    from,
    sealed: path.join(root, 'sealed'),
    to: path.join(root, 'out'),
    key: crypto.randomBytes(32).toString('hex'),
  };
}
const identity = { run: '123', sha: 'a'.repeat(40), product: 'GankInterview', version: '2.6.2' };

test('both products transfer installers and signatures, never source or plaintext', (t) => {
  for (const [product, version] of [
    ['GankInterview', '2.6.2'],
    ['Desktophelper', '2.6.3'],
  ]) {
    const { from, sealed, to, key } = fixture(t);
    const secret = crypto.randomBytes(64);
    fs.writeFileSync(path.join(from, 'other.key'), secret);
    for (const platform of ['windows', 'mac-arm64', 'mac-x64']) {
      const context = { ...identity, product, version, platform };
      for (const file of names(product, version, platform)) fs.writeFileSync(path.join(from, file), secret);
      transfer('seal', context, key, from, sealed);
      transfer('open', context, key, sealed, to);
    }
    assert.equal(fs.readdirSync(sealed).length, 10);
    assert.equal(fs.readdirSync(to).length, 10);
    for (const file of fs.readdirSync(to)) {
      assert.notEqual(file, 'other.key');
      assert.deepEqual(fs.readFileSync(path.join(to, file)), secret);
      assert.ok(!fs.readFileSync(path.join(sealed, file + '.sealed')).includes(secret));
    }
  }
});

test('reject swapped revisions, runs, keys, partial or modified installers', (t) => {
  const { from, sealed, to, key } = fixture(t);
  const context = { ...identity, platform: 'windows' };
  const files = names(context.product, context.version, context.platform);
  for (const file of files) fs.writeFileSync(path.join(from, file), 'fixture');
  transfer('seal', context, key, from, sealed);
  for (const changed of [
    { sha: 'c'.repeat(40) },
    { run: '124' },
    { product: 'Desktophelper' },
    { version: '2.6.4' },
  ]) {
    assert.throws(() => transfer('open', { ...context, ...changed }, key, sealed, to));
  }
  assert.throws(() => transfer('open', context, 'a'.repeat(64), sealed, to));
  assert.throws(() => transfer('open', context, '', sealed, to));
  const first = path.join(sealed, files[0] + '.sealed');
  fs.appendFileSync(first, 'x');
  assert.throws(() => transfer('open', context, key, sealed, to));
  fs.unlinkSync(first);
  assert.throws(() => transfer('open', context, key, sealed, to));
  assert.deepEqual(fs.readdirSync(to), []);
});
