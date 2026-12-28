#!/usr/bin/env node
// QuoteMem automatic memory for the OpenAI Codex CLI.
//
// One entry point for every Codex lifecycle hook and for the legacy `notify`
// program. Each call is a short-lived process; the shared adapter core
// (./core, a copy of integrations/core) keeps the state in files and a
// detached background flusher sends the batches.
//
//   node hook.mjs [event]     a hook: the JSON input arrives on stdin
//   node hook.mjs notify JSON the legacy notify program: the JSON is the last argument
//   node hook.mjs flush       start the background flusher if anything is queued
//
// Codex events and what they do:
//   SessionStart      queue what idle or crashed sessions left; start the flusher
//   UserPromptSubmit  record the message; silent forget on a forget request,
//                     else a gated recall; the result goes to the model as
//                     hookSpecificOutput.additionalContext (never shown in the TUI)
//   Stop              record the final assistant reply; every N user turns a
//                     batch is queued for /memory/add
//   Interrupt         close the turn without a reply (the user's words are kept)
//   SessionEnd        queue what is left
//
// The hook never blocks the user and never fails a turn: it always exits 0,
// prints nothing or one valid JSON object, and uses systemMessage for chat notices. It logs
// to <state>/quotemem.log only (counts, codes and request ids; never text or
// the token).
import { isCommand, loadEntry } from './core/entry.mjs';

const active = await loadEntry('codex/hook.mjs', import.meta.url);
const runner = active ?? await import('./runner.mjs');
export const { codexHome, defaultStateDir, handle, promptOutput } = runner;

if (!active && isCommand(import.meta.url)) runner.main().catch(() => process.exit(0));
