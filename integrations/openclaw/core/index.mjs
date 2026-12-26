// QuoteMem adapter core: zero-dependency Node (>= 20.3) modules shared by
// every host adapter (DSH, Claude Code, Codex, OpenCode, …).
//
// This folder is the source of truth. Each adapter ships a byte-identical
// copy (`node integrations/core/sync.mjs` writes them, `--check` verifies),
// because an installed plugin cannot reach files outside its own folder.
export { CLIENT_HEADER, MAX_ID_CHARS, MIN_INJECT_CHARS, OFF, ON, clientId, flag, integer, osUser, present, publicSettings, resolveSettings } from './config.mjs';
export { MARKS, REDACT_MARGIN, candidateTokens, headOf, hide, matchTokens, normalizeValue, redactText } from './redact.mjs';
export {
  LEFT_OUT_MESSAGE, SALT_HEADER, SECRETS_HEADER, declaredHeaders, keepsSecrets,
  leaving, maskForgotten, maskWindows, noteSecrets, redactFor, redactHead,
  secretsFile, valueDigest, valueSalt, wordsLock, writeContext, writeWords,
} from './secrets.mjs';
export { endsWithQuestion, isCommand, isMemoryRelated, isQuestion, isTrivial, sentences } from './gate.mjs';
export {
  FORGET_HEADER, MEMORY_OFF_HEADER, RECALL_HEADER, SETUP_HEADER, UNAVAILABLE_HEADER,
  UNKEPT_HEADER, WAITING_HEADER, setupHeader, chatForgetNote, cutHit, fitContext, forgetNote,
  forgetReadingNote, forgetUnreadNote, forgetUnsureNote, formatRecall, hitMemory, isEvidenceHit,
  plainForgetDone, unavailableNote, unkeptEarlierNote, unkeptNote, waitingNote,
} from './format.mjs';
export { authHeaders, callJson, checkedGet, clientHeaders, codeOf, errKind, healthOk, postJson, retryAfterMs, retryable } from './http.mjs';
export { OWNER_LOOKUP_MS, checkListener, describeRefusal, listenerAddress, listenerConnection, listenerProof, onThisComputer, pinnedUrl, plainAddress, requestOn, sameService, thisComputerHost } from './listener.mjs';
export { buildJobs, cutBatch, localOffset, newCaptureState, recordTurn, sha16, textOf, timeOf, wireMessage } from './capture.mjs';
export { ADD_HEADERS, AUTH_PAUSE_MS, backoffMs, chatForgetsOf, deferMs, pollDelayMs, rotateJob, sendAdd, validJob } from './send.mjs';
export {
  DIRECT_START_FILE, STARTED_DIRECTLY_VAR, alive, bootTime, endBy, homeDir, hostName,
  launcherCheck, ownerGone, ownerRecord, portOwner, portOwnerAsync, processStartedAt,
  settleLaunches, spawnDetached, spawnDetachedAsync, userPort,
} from './proc.mjs';
export { adoptLock, handLock, lockHeld, readJson, releaseLock, stateKey, touchLock, tryLock, withLock, writeFileAtomic } from './lock.mjs';
export { fileSink, makeLog } from './log.mjs';
export { ACCEPTED_MAX_WAIT_MS, ACCEPTED_READ_TIMEOUT_MS, DiskQueue, FORGET_CONFLICT_ATTEMPTS, FORGET_EARLIER_WAIT_MS, FORGET_TOOL_WAIT_MS, FLUSHER_PATH, IDLE_LOCK_STALE_MS, PROBE_EVERY_MS, jobKey, ownerKey, runFlusher } from './diskqueue.mjs';
export {
  FORGET_READ_ROUTE, MAX_FORGET_STATEMENT_CHARS, carryOnDisk, forgetBody, forgetReadBody,
  forgetRequestId, memoryKey, readForgetRequests, readRequestId, requestKey, FORGOTTEN_KEEP_MS,
  forgottenFile, forgottenFiles, runForget, statementsOf,
} from './forget.mjs';
export { RecallBreaker, SEARCH_HITS, newRecallMemo, recallBlock, recallQuery, recallTurn, recentIds, rememberIds, searchBody, searchRecall } from './recall.mjs';
export {
  RECENT_CHARS, RECENT_MAX, RECENT_MAX_AGE_MS, RECENT_READ_MS, leansOnReplies, listStateFolder,
  mayAskToForget, namesSecret, noteForgetTime, readRecent, recentWords,
  waitsElsewhere,
} from './recent.mjs';
export {
  FIRST_PROMPT_WAIT_MS, FORGET_WAIT_MS, HookMemory, SAVED_SEARCHABLE_MS, LISTENER_NOTE_MS,
  alignTurns, forgetWaitWithin, queueOwnerSessions, runIdleWaiter,
} from './hooks.mjs';
export { readTokenFile, resolveToken, serviceToken, serviceTokenFile } from './token.mjs';
export { CURSOR_CLI_CONTEXT_VERSION, CURSOR_CONTEXT_VERSION, cursorCliVersion, cursorPromptContext, foreignHost, markNative, nativeAdapterFor, nativeInstalled, nativeMarkers } from './native.mjs';
export { CONVERSATION_MAX_BYTES, conversationTurns, cursorStampTime, lastAssistantReply, lastAssistantText, promptHead, readConversation, replyFromLines, replyFromSteps, turnReply, turnsFromLines } from './transcript.mjs';
export {
  DEFAULT_PORT, SERVICE_RELEASE, capLog, dataDirOf, ensureService, isLoopbackUrl, localService,
  readEnvFile, readServiceEnv, olderState, refused, replaceOlder, serviceEnvironment, servicePaths,
  serviceState, setupNote, stopService,
} from './autostart.mjs';
export { hookToolServer } from './tool-server.mjs';
