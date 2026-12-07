# Architecture

## Current implementation

- **Training devices** (`devices.py`, `device_assessment.py`, `engines/hardware_probe.py`): read-only local/remote inventory, active-session target selection and model-aware advice. Uses the same registry as training. First-use SSH host keys are recorded; changed keys require the explicit new-instance action. Passwords remain in memory. The remote inspector uses fixed Python source and parsed connection data, never executes user SSH text as shell code. A missing model environment is separate from missing GPU hardware; actual training still requires a short run.

- **Model contracts** (`model_profiles.py`): pinned recording rules and single-model project identity, shared phonetic/use-case coverage, per-model text limits and sample rates. The catalog distinguishes data preparation from execution and real GPU verification. Only VoxCPM2 currently has an executor.
- **Model data** (`model_data.py`): verifies frozen clips and original-source hashes, derives target-rate copies directly from originals, exports JSONL/GPT-SoVITS lists/CosyVoice annotation files and explicitly reports unperformed feature extraction. Legacy low-rate sources are flagged. New campaign contracts reject mixed models, cross-trial initialization and shared output paths; data hashes are checked before each trial.

- **UI**: static HTML/CSS/ES modules, served by the API. No Node build or external CDN is needed.
- **API**: FastAPI with typed input validation, loopback-only default binding and same-client write markers.
- **State**: SQLite JSON documents for datasets, clips, frozen snapshots, observed runs, comparisons and variants.
- **Assets**: opaque UUID WAV names under the configured application data directory; API paths resolve only through stored IDs.
- **VoxCPM observation adapter**: parses train/val updates and optional fixed-seed evaluation JSON. It ignores audio-generation progress bars.
- **SSH observer**: Paramiko, explicitly pinned SHA256 host fingerprint, credentials in session memory, bounded tail reads, idle expiry, shutdown cleanup.
- **Recording planner**: original built-in corpus plus a versioned prompt and validated structured output. Category coverage, duplicates, English opt-out and spoken numeric forms are checked before saving. Recording tasks remain pending until reviewed; recorded clips retain planned and actual text separately.
- **Training preparation policy**: a deterministic, versioned VoxCPM2 LoRA product preset calculates stage duration, remaining work, per-batch category quotas and text length. Accepted recording time and pending tasks are separate. Supplement goals anchor to the first batch rather than moving as data accumulates. The LLM cannot override these quotas; public beginner requests have no count/category configuration fields. These presets are not official engine minimums or quality guarantees.
- **Text provider**: HTTPX Chat Completions adapter. Provider address/model/options persist; keys and test status live only in process memory. A real test request is required before generation. Redirects are disabled and errors do not expose raw upstream bodies. Audio is not sent to this adapter.
- **Course worker** (`courses.py`): one worker, durable target/allocation/progress, request idempotency and immutable provider configuration. Each validated plan is atomically inserted with its course/batch association, so resume reconciles saved batches even if the progress write was interrupted. Startup marks abandoned work interrupted; it never spends API credits automatically on restart.
- **Intake** (`intake.py`): server-selected original names, raw SHA256 and normalized PCM fingerprint, FFmpeg conversion without noise suppression or time stretching, explicit 3–30 second context ranges. Multi-task source ranges keep common provenance. Conversion failure retains the original. Missing FFmpeg is an actionable failure, not success.
- **Recorder** (`recorder.js`): MediaRecorder capability selection, serialized IndexedDB chunks, input meter, explicit final take upload and microphone cleanup on stop/navigation. Unit tests replace hardware; physical browser acceptance is separate.
- **Audio provider/review** (`audio_review.py`): separate keys and capability tests, either multipart transcriptions or Chat input_audio. Expected answers are never sent to ASR. Versioned number normalization and diffs are review evidence; timestamps come only from valid provider output. Acceptance binds audio, actual text and current plan revision. Mapping/text edits invalidate evidence, duplicate takes are excluded, and overlapping approved ranges are rejected.
- **Mobile receiver** (`mobile.py`): created only by explicit pairing, separate Uvicorn listener with just page/upload routes, in-memory short-lived upload credential, fixed dataset, size/count/origin checks and revocation/expiry. Main app remains loopback-only. No public tunnel, administrator API, credentials or download route on the mobile listener.
- **Body limit** (`body_limit.py`): bounds actual request bytes before multipart parsing, with a spooled temporary buffer, including chunked requests.

## Objects and provenance

`Dataset -> Clip -> FrozenSnapshot -> ObservedRun`

`Comparison -> Variant -> Rating / PreferredVariant`

`Course -> ScriptPlan -> Segment -> OriginalSource -> Candidate(Clip) -> AudioReview -> ReviewDecision`

SQLite documents store courses, source metadata, audio profiles/reviews and audit decisions in the same existing `objects` table, preserving old datasets. Raw/converted source assets live in `.studio/sources`, clips remain in `.studio/audio`, and browser drafts remain local to IndexedDB. Frozen exports retain source IDs/ranges and review references in addition to original plan provenance.

A run can reference a frozen dataset revision. A variant can reference a run and checkpoint label. A comparison owns immutable prompt text and declared generation settings. Original audio bytes are retained; current clip edits do not change frozen snapshot rows.

The lowest validation-loss candidate belongs to the observed run. The chosen listening variant belongs to a comparison. They are never synchronized automatically.

## Adapter evolution

Keep four roles separate:

1. Dataset adapter: validate format and export a revision for an engine.
2. Training adapter: build an engine-specific plan and report structured events.
3. Executor: local or SSH process lifecycle, exit codes, cancellation and artifact transfer.
4. Inference adapter: generate a declared comparison suite with an exact checkpoint and preset.

The guided workflow coordinates automatic audio review, source-group partitioning and immutable snapshots. `training.py` prepares a dedicated local/SSH engine, probes real dependencies/GPU/base-file hashes, requires an independent dry-run and creates a durable three-trial campaign. `engines/campaign_worker.py` launches sequential engine processes and reports actual updates, exit codes and saved-result checks. `voxcpm_bridge.py` imports the user's official trainer, seeds validation independently and preserves each trial's best saved candidate. Policy defaults are versioned product choices, not engine guarantees.

`auditions.py` and `engines/audition_worker.py` generate three same-condition candidates, retain raw audio, provide common-RMS playback copies and export the user's chosen adapter plus reference, preset, archived inference rules and integrity manifest. Bridge code is archived per job; credentials stay in web-process memory. Checkpoint hashes and matching protocols gate completion and export. GPU target concurrency is serialized across projects. Actual VoxCPM2/GPU/vendor/AutoDL integration remains unverified; synthetic child-process tests verify orchestration only.

Future structured events should include `run_id`, `step`, `metric_name`, `evaluation_protocol_id`, `value`, and `observed_at`. Checkpoint records must include asset hashes and a data revision. Metric comparisons across different data revisions or evaluation protocols must be explicit.

## Local trust boundary

The application is a single-user local tool, not a hosted multi-tenant service. Do not expose its port to the internet. SSH host/path choices are deliberate user inputs. The legacy observer only reads logs. The explicit engine executor uploads owned scripts/data and starts known Python entrypoints in a dedicated directory. SSH instruction text is parsed as connection data, never executed as shell code; fingerprints are checked before password authentication. No executor powers off or purchases a machine. Idle transport cleanup does not stop detached jobs.

Public hosting, authentication, remote filesystem browsing, keychain integration, encryption at rest and data deletion policies require separate implementation and review.
