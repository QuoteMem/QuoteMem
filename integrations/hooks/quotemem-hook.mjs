#!/usr/bin/env node
// quotemem-hook: automatic QuoteMem memory for hook-based agents.
//
//   quotemem-hook <host> [event] < payload.json
//   quotemem-hook mcp                 the QuoteMem MCP server (stdio)
//
// <host> is gemini, cursor, cline, goose or devin; [event] is the host's
// event name (taken from the payload when omitted). The hook reads the
// host's JSON payload on stdin and prints exactly what the host expects on
// stdout (or nothing). It
//   - saves the conversation every QUOTEMEM_CAPTURE_EVERY user turns through
//     a detached background flusher (the hook never waits for /memory/add);
//   - adds retrieved memories to the model context when the user asks about
//     the past or about themselves;
//   - forgets what the user asks to forget and tells the model in one note.
// On Cursor versions before CURSOR_CONTEXT_VERSION (core/native.mjs) the
// prompt hook cannot add context: recall is the session digest plus the MCP
// tools, and a forget gets no note. Cursor's CLI runs no prompt or stop
// hook: its turns are saved, and their forgets carried out, at each run's
// sessionEnd from the chat's transcript (HookMemory.catchUp).
// It always exits 0. When QuoteMem is down, misconfigured or slow, the hook
// prints the host's "carry on" answer and the turn goes on without memory.
// Warnings go to <state dir>/quotemem.log, never to stdout, and never carry
// the token or message text.
import { isCommand, loadEntry } from './core/entry.mjs';

const active = await loadEntry('hooks/quotemem-hook.mjs', import.meta.url);
const runner = active ?? await import('./runner.mjs');
export const { runHook } = runner;

if (!active && isCommand(import.meta.url)) runner.main();
