# LMDB: an open reader can retain a snapshot after the commit log has fully trimmed

**Result:** On main `457c85e402b102e13c3cd2fa50445878acab9324`, the old applied-event retention pattern did not reappear in this control. All end-of-run samples had the log floor at the current applied revision, zero unapplied bytes, and zero retained pending-key bytes. A held, adjacency-backed iterator did retain an old snapshot. Closing it freed that account category without requiring another write.

| At commit 12 | Hot hub | Spread keys |
| --- | ---: | ---: |
| Old snapshot charged with iterator open | 814,824 bytes | 1,314,704 bytes |
| Old snapshot charged after close | 0 | 0 |
| Post-GC heap drop on close, two forks | 1.01 MiB | 2.00 MiB |
| Post-GC heap with no iterator, two forks | ~16.3 MiB | ~16.3 MiB |

The snapshot account includes modeled Java and native bytes; it isn't a heap measurement. The spread workload touched more rows but did **not** leave the process with higher post-GC heap in the no-reader control at this size. The current built index differed by topology: do not interpret charged total as memory in one class of objects.

An early-close calibration opened and read one result at commit 4, then closed immediately. Its commit-12 heap was around 20.4–20.5 MiB, much like closing the long-lived reader at commit 12 and above the never-opened baseline. The residual is therefore not evidence of reader retention by itself. The measured close effect within a fork and direct account deltas are the cleaner signals. A preliminary variant that drained the held result before closing was excluded: reading 16,000 values in the hot arm but four in the spread arm added a different workload to the close measurement.

Do not extrapolate to the three-billion-triple incident. This run used 192,000 inserts into pre-seeded IDs per fork, a 1 GiB heap, and idle explicit-GC checkpoints. The next useful production breadcrumb is a single aligned sample after GC with retained-snapshot bytes, retained pending-key bytes, active exact views, and data/applied/floor/head revisions; account for whether an iterator was actually consumed before comparing heap. If the live heap rises with no retained categories and the floor moves, capture class allocation/live-object data before blaming an applied-log leak.

See README.md, summary.csv, and the full numeric checkpoint samples in samples.csv.
