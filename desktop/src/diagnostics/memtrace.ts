import { contentTracing } from 'electron';

// Opt-in global memory tracing for leak hunts. When PHARMACORE_MEMTRACE=<path> is set,
// records periodic detailed memory dumps (memory-infra) for PHARMACORE_MEMTRACE_SECONDS
// (default 300) and writes the trace JSON to the path. No effect when unset; diagnostics only.
export function maybeStartMemoryTrace(log: (msg: string) => void): void {
  const out = process.env.PHARMACORE_MEMTRACE;
  if (!out) return;
  const seconds = Number(process.env.PHARMACORE_MEMTRACE_SECONDS || 300);
  contentTracing
    .startRecording({
      included_categories: ['memory-infra', 'disabled-by-default-memory-infra'],
      memory_dump_config: { triggers: [{ mode: 'detailed', min_time_between_dumps_ms: 10_000, type: 'periodic_interval' }] },
      nativeHeapProfiling: { samplingInterval: 65_536 },
    } as Parameters<typeof contentTracing.startRecording>[0])
    .then(() => {
      log(`memtrace: recording ${seconds}s -> ${out}`);
      const timer = setTimeout(async () => {
        try {
          const saved = await contentTracing.stopRecording(out);
          log(`memtrace: saved ${saved}`);
        } catch (err) {
          log(`memtrace: stop failed ${String(err)}`);
        }
      }, seconds * 1000);
      timer.unref();
    })
    .catch((err) => log(`memtrace: start failed ${String(err)}`));
}
