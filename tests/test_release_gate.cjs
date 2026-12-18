const {test} = require('node:test');
const assert = require('node:assert/strict');
const {releaseGate} = require('../scripts/release_gate.cjs');

const context = {repo: {owner: 'owner', repo: 'napper-ha'}, sha: 'release-sha'};

test('release gate requires all six successful push jobs on the exact main commit', async () => {
  for (const problem of [
    'pending',
    'failed',
    'pull-request-run',
    'missing',
    'skipped',
    'absent-run',
    'missing-sonar',
    'failed-sonar',
    null,
  ]) {
    const github = {
      rest: {
        actions: {
          listWorkflowRuns: async args => {
            assert.equal(args.head_sha, context.sha);
            assert.equal(args.branch, 'main');
            assert.equal(args.event, 'push');
            return {
              data: {
                workflow_runs:
                  problem === 'absent-run'
                    ? []
                    : [
                        {
                          id: args.workflow_id,
                          event:
                            problem === 'pull-request-run' ? 'pull_request' : 'push',
                          status: problem === 'pending' ? 'in_progress' : 'completed',
                          conclusion: problem === 'failed' ? 'failure' : 'success',
                        },
                      ],
              },
            };
          },
          listJobsForWorkflowRun() {},
        },
      },
      paginate: async (_, args) => {
        const names =
          args.run_id === 'ci.yml'
            ? ['secrets', 'python', 'package', 'SonarQube scan']
            : ['hacs', 'hassfest'];
        return names
          .filter(
            name =>
              !(problem === 'missing' && name === 'python') &&
              !(problem === 'missing-sonar' && name === 'SonarQube scan')
          )
          .map(name => ({
            name,
            conclusion:
              problem === 'skipped' && name === 'package'
                ? 'skipped'
                : problem === 'failed-sonar' && name === 'SonarQube scan'
                  ? 'failure'
                  : 'success',
          }));
      },
    };
    if (problem) await assert.rejects(releaseGate({github, context}));
    else await releaseGate({github, context});
  }
});
