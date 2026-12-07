# Workbench task contract

The local control plane is available as `ai-ops agent harness`. An operator
or a document/table integration invokes the same commands. JSON documents
carry editable bodies, schedules and reference metadata. Run, document, SOP
revision, step and event IDs link the records. Keep the SQLite database under
the deployment's private DATA_DIR, on a local filesystem. A document body may
be Markdown inside a JSON string. Media bytes stay with the storage provider.

## Submit, edit and inspect

- `edit ID EXPECTED_REV FILE` creates revision 1 when EXPECTED_REV is zero.
  A stale edit fails. `document ID --version N` reads that immutable version.
- A recipe contains an ordered array named `steps`. Each entry names a role,
  capability, channel, account, acceptance criteria and optional budget,
  inputs and dependencies. Dependencies must precede the consuming step.
- `plan RUN GOAL SCOPE SOP VERSION DOCUMENT` creates the task and action
  records from an exact recipe. Retrying with the same identity is idempotent.
- Each claim reads the latest input document. An optional ISO timestamp with
  offset in its `not_before` field defers new claims. A running step retains
  its input revision; it cannot overwrite a later document edit. To repeat
  completed work on a new revision, submit a distinct run.
- `read RUN` returns steps, input revisions, artifact references, independent
  channel receipts and timestamped history. Reading historical state is the
  default replay operation and never invokes a worker.

## Bind and run

The deployment supplies a private JSON file with a `bindings` array. Each
binding names one bot, role, capability, channel, account, maximum budget,
execution timeout, argument vector and an explicit `external_effect` flag.
The file is trusted operator configuration. Keep credentials in the runtime.
A document cannot select an executable or grant itself access. Use separate
service identities for different installation/account scopes.

Call `work RUN DEPLOYMENT_FILE` from the deployment scheduler. A call executes
at most one ready action. Competing workers claim under a database transaction.
Missing permission or insufficient budget blocks that action. Other independent
steps remain runnable. Replacing the binding file enables a later claim.
The worker reads one UTF-8 JSON request on stdin and writes a JSON object with
a nonempty string `receipt` plus any outputs on stdout. Dependencies receive
committed upstream receipts. Workers receive a stable per-action idempotency
key. An external provider must honor it where available. The deployment adapter
creates or invokes bots and verifies the action's acceptance criteria.

Each completed step is a persistent checkpoint. `pause RUN` prevents new
claims; `resume RUN` restores scheduling. A lost local claim can be reclaimed
after the deadline. For side effects, an expired lease, failed command or
ambiguous response records an unknown outcome. Inspect the destination first,
then use `reconcile RUN STEP EVIDENCE --delivered` or `--absent`. Failed local
steps can likewise be reconciled and retried. Late holders cannot complete
another worker's lease. Events and escalation states remain queryable across
restarts, including beyond 24 hours.

## Media and verification

Run `python examples/workbench_capture.py` in an installed checkout with
Playwright Chromium, Playwright FFmpeg and system FFmpeg on PATH. The example
uses temporary private storage and a synthetic offline page. It creates a
recipe, revises the script, dispatches a recorder, decodes every frame and
reopens its receipt by run ID. Local recording and trimming use no inference.

The bundled `python -m ai_ops.agent_contract.media_worker PRESETS.json` worker
selects a deployment-owned capture preset by name. Each preset gives an output
directory and a method. Use `page` with a self-contained local HTML source,
`obs` with the active scene and replay buffer, or `trim` with a source media
path, start_seconds and seconds. OBS on Windows can return a path mapped using
host_dir and mounted_dir in WSL. See [local capture](local-media-capture.md).
The receipt includes reference, source, method, timecodes, dimensions, track
types, decoded duration and SHA-256. Local and authorized external references
can be carried separately in step inputs. For speech recognition or generated
voice/video, bind a distinct capability to a deployment-provided command.

| Verification | Evidence |
| --- | --- |
| macOS browser recording | Local-capture PR 50 reports an actual synthetic color-change recording and decode |
| Linux under WSL | Synthetic task recorded 1280 by 720 video, 1.92 seconds, fully decoded; a separate trim test checks video and audio |
| Recovery and scope | Automated concurrent claims, stale revision, independent permissions, pause/resume, unknown receipts and a clock advanced beyond 24 hours |
| Native Windows / Linux desktop / macOS desktop, live OBS, external generation | Deployment integration required; mapping and replay behavior have synthetic tests |
