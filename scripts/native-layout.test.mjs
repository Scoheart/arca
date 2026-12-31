import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';

const root = new URL('../', import.meta.url);
const read = name => readFileSync(new URL(name, root), 'utf8');

test('both desktop products use the native package', () => {
  const pkg = JSON.parse(read('package.json'));
  assert.equal(pkg.name, 'agent-gateway');
  assert.match(pkg.scripts['build:cli'], /swift build .*agent-gateway/);
  assert.match(pkg.scripts['dev:desktop'], /apps\/macos/);
  for (const file of ['Cargo.toml','Cargo.lock','apps/desktop','apps/cli','packages/core',
    '.github/scripts/build-dual-app-dmg.sh']) {
    assert.equal(existsSync(new URL(file, root)), false, file);
  }
});

test('release and development tools use the canonical repository', () => {
  for (const file of ['scripts/release-version.mjs','.github/scripts/verify-stable-release.sh','README.md']) {
    assert.ok(read(file).includes('Scoheart/agent-gateway'), file);
  }
  assert.doesNotMatch(read('.github/dependabot.yml'), /apps\/desktop|ecosystem: cargo/);
});

test('registry rows wrap quotas independently of the model and context columns', () => {
  const picker = read('apps/macos/Sources/GatewayMac/Views/RegistryBrowserSheet.swift');
  assert.ok(picker.includes('quota: item.quotaLabel'));
  assert.ok(picker.includes('Text(quota)') && picker.includes('.fixedSize(horizontal: false, vertical: true)'));
  assert.ok(picker.includes('.frame(minHeight: 50)'));
});
