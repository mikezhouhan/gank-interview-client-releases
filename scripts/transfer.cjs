'use strict';
// Public Actions may retain encrypted packages only. Bind each file to its build and filename.
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

function names(product, version, platform) {
  const base = product + '-' + version;
  if (platform === 'windows') return [base + '.exe', 'latest.yml'];
  if (!['mac-x64', 'mac-arm64'].includes(platform)) throw Error('Unknown platform');
  const mac = base + '-' + platform.slice(4);
  return ['.dmg', '.zip'].flatMap((ext) => [mac + ext, mac + ext + '.update.yml']);
}

function transfer(action, context, keyHex, from, to) {
  if (!/^[0-9a-f]{64}$/.test(keyHex)) throw Error('Missing DESKTOP_TRANSFER_KEY');
  const { run, sha, product, version, platform } = context;
  if (
    !/^\d+$/.test(run) ||
    !/^[0-9a-f]{40}$/.test(sha) ||
    !['GankInterview', 'Desktophelper'].includes(product) ||
    !/^\d+\.\d\.\d$/.test(version)
  )
    throw Error('Invalid bundle identity');
  const key = Buffer.from(keyHex, 'hex');
  fs.mkdirSync(to, { recursive: true });
  for (const file of names(product, version, platform)) {
    const aad = Buffer.from(JSON.stringify([run, sha, platform, file]));
    if (action === 'seal') {
      const plain = fs.readFileSync(path.join(from, file));
      if (!plain.length) throw Error('Empty artifact');
      const iv = crypto.randomBytes(12);
      const cipher = crypto.createCipheriv('aes-256-gcm', key, iv);
      cipher.setAAD(aad);
      const data = Buffer.concat([iv, cipher.update(plain), cipher.final(), cipher.getAuthTag()]);
      fs.writeFileSync(path.join(to, file + '.sealed'), data, { flag: 'wx' });
    } else if (action === 'open') {
      const data = fs.readFileSync(path.join(from, file + '.sealed'));
      const cipher = crypto.createDecipheriv('aes-256-gcm', key, data.subarray(0, 12));
      cipher.setAAD(aad);
      cipher.setAuthTag(data.subarray(-16));
      const plain = Buffer.concat([cipher.update(data.subarray(12, -16)), cipher.final()]);
      fs.writeFileSync(path.join(to, file), plain, { flag: 'wx' });
    } else throw Error('Bad transfer action');
  }
}

if (require.main === module) {
  const env = process.env;
  const common = {
    run: env.GITHUB_RUN_ID,
    sha: env.DESKTOP_SOURCE_SHA,
    product: env.PRODUCT,
    version: env.TAG.slice(1),
  };
  if (process.argv[2] === 'seal') {
    transfer(
      'seal',
      { ...common, platform: env.DESKTOP_PLATFORM },
      env.DESKTOP_TRANSFER_KEY,
      'source/release',
      'sealed',
    );
  } else if (process.argv[2] === 'open') {
    for (const platform of ['windows', 'mac-x64', 'mac-arm64']) {
      transfer('open', { ...common, platform }, env.DESKTOP_TRANSFER_KEY, 'sealed', 'packages');
    }
  } else throw Error('Bad transfer action');
}
module.exports = { names, transfer };
