#!/bin/bash
# Verify the exact release commit passed the main-branch CI workflow.
set -euo pipefail
runs="repos/${GITHUB_REPOSITORY}/actions/workflows/ci.yml/runs?event=push&branch=main&head_sha=${SHA}&status=success&per_page=1"
passed=$(gh api "$runs" --jq '.workflow_runs[0].head_sha // ""')
if [ "$passed" != "$SHA" ]; then
  echo "::error::CI must pass on ${SHA} before publication."
  exit 1
fi
echo "CI passed on ${SHA}."
