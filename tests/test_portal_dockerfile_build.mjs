import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const repoRoot = path.resolve(__dirname, '..');
const dockerfilePath = path.join(repoRoot, 'deploy', 'portal.Dockerfile');

test('portal docker image builds Vue portal_ui without legacy frontend copy', () => {
  const dockerfile = fs.readFileSync(dockerfilePath, 'utf8');

  assert.match(dockerfile, /COPY portal_ui\/package\.json portal_ui\/package-lock\.json \.\/portal_ui\//);
  assert.match(dockerfile, /npm --prefix portal_ui ci/);
  assert.match(dockerfile, /npm --prefix portal_ui run build/);
  assert.match(dockerfile, /COPY --from=portal-builder \/app\/frontend\/portal \.\/frontend\/portal/);
  assert.doesNotMatch(dockerfile, /COPY frontend\/ \.\/frontend\//);
  assert.doesNotMatch(dockerfile, /npm run build:viewer/);
});

test('portal docker image starts backend via python entrypoint', () => {
  const dockerfile = fs.readFileSync(dockerfilePath, 'utf8');

  assert.match(dockerfile, /CMD \["python", "backend\/app\.py"\]/);
  assert.doesNotMatch(dockerfile, /CMD \["uvicorn", "backend\.app:app"/);
});
