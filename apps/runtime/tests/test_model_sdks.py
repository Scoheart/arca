"""Offline contracts for the optional SDK metadata projection."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "sdk/models.mjs"


@unittest.skipUnless(shutil.which("node"), "Node.js required")
class ModelSDKTests(unittest.TestCase):
    def test_projection_and_no_prompt_contract(self):
        code = r"""
import assert from 'node:assert/strict';
import {pathToFileURL} from 'node:url';
const {collectModels, projectModels} = await import(pathToFileURL(process.argv[1]));
assert.deepEqual(projectModels([
  {value:'alias', displayName:'Alias', supportedEffortLevels:['low','high'],
   defaultEffort:'high', isDefault:true, secret:'never projected'},
  {id:'alias',name:'Duplicate'},
  {id:'https://private.invalid',name:'Invalid'},
  {id:'disabled',name:'Disabled',policy:{state:'disabled'}},
  {id:'unknown',name:'Unknown'},
]), [
  {id:'alias',name:'Alias',efforts:['low','high'],default_effort:'high',is_default:true},
  {id:'unknown',name:'Unknown',efforts:[],default_effort:null,is_default:false},
]);
const projected = projectModels([{id:'m',name:'M',supportedReasoningEfforts:['low','high'],
  defaultReasoningEffort:'high',isDefault:true}]);
assert.deepEqual(projectModels(projected), projected);
let calls = [], opts, closed = 0;
const load = async name => {
  calls.push(name);
  return {query({prompt, options}) {
    opts = options;
    const it = prompt[Symbol.asyncIterator]();
    return {
      next() { return it.next(); },
      async supportedModels() {
        // The input remains pending until aborted, and never yields a user message.
        return [{value:'model',displayName:'Model',efforts:['low'],defaultEffort:'low'}];
      },
      close() { closed++; },
    };
  }};
};
for (const [kind, env] of [
  ['claude',{HOME:'/tmp', ANTHROPIC_API_KEY:'synthetic', OTHER_TOKEN:'private'}],
  ['codebuddy',{HOME:'/tmp', CODEBUDDY_API_KEY:'synthetic', OTHER_TOKEN:'private'}],
]) {
  const rows = await collectModels(kind, '/synthetic/cli', env, load);
  assert.equal(rows[0].id, 'model');
  assert.equal(opts.env.OTHER_TOKEN, undefined);
  assert.deepEqual(opts.tools, []);
  assert.equal((await opts.canUseTool()).behavior, 'deny');
  assert.equal(opts.abortController.signal.aborted, true);
}
assert.equal(closed, 2);
assert.deepEqual(calls, ['@anthropic-ai/claude-agent-sdk','@tencent-ai/agent-sdk']);
let started=0, stopped=0, listed=0, copilotOptions;
const copilot = async name => ({
  RuntimeConnection:{forStdio: ({path}) => ({path})},
  CopilotClient:class {
    constructor(o) { copilotOptions=o; }
    async start() { started++; }
    async listModels() { listed++; return [{id:'m',name:'M',supportedReasoningEfforts:['high'],defaultReasoningEffort:'high'}]; }
    async stop() { stopped++; }
  },
});
assert.equal((await collectModels('copilot','/synthetic/cli',
  {HOME:'/tmp',COPILOT_ACCESS_TOKEN:'synthetic',OTHER_TOKEN:'private'},copilot))[0].id,'m');
assert.equal(copilotOptions.useLoggedInUser,false);
assert.equal(copilotOptions.gitHubToken,'synthetic');
assert.equal(copilotOptions.env.OTHER_TOKEN,undefined);
assert.equal(started,1); assert.equal(listed,1); assert.equal(stopped,1);
const forbidden = async () => { throw Error('must not load'); };
for (const [kind, env] of [
  ['claude',{}], ['codebuddy',{}], ['copilot',{}], ['qoder',{QODER_TOKEN:'synthetic'}],
  ['copilot',{COPILOT_ACCESS_TOKEN:'synthetic',OPENAI_API_KEY:'synthetic'}],
  ['unknown',{}],
]) {
  assert.deepEqual(await collectModels(kind,'/synthetic/cli',env,forbidden),[]);
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            env = {"PATH": os.environ["PATH"], "HOME": tmp, "TMPDIR": tmp}
            cmd = ["node", "--input-type=module", "-e", code, str(SCRIPT)]
            sandbox = Path("/usr/bin/sandbox-exec")
            if sys.platform == "darwin" and sandbox.is_file():
                cmd = [
                    str(sandbox),
                    "-p",
                    "(version 1)(allow default)(deny network*)",
                    *cmd,
                ]
            p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(p.returncode, 0, p.stderr[-1500:])

    def test_unsupported_cli_outputs_one_empty_array(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"PATH": os.environ["PATH"], "HOME": tmp, "TMPDIR": tmp}
            p = subprocess.run(
                ["node", str(SCRIPT), "qoder", "/synthetic/cli"],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(p.returncode, 0)
            self.assertEqual(p.stdout, "[]\n")
            self.assertEqual(p.stderr, "")
