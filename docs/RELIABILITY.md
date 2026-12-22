# Indexing reliability

## Recovery

The upload commits the PDF and job before publishing. Opening Library retries a missed notification. Vercel Cron also requests `GET /api/v1/internal/recover` once per day. The route compares the bearer value against a separate `CRON_SECRET`. Migration 010 grants the web role permission to claim a bounded list of due job IDs across tenants. It does not grant access to additional documents. Jobs whose leases are still valid remain untouched.

The scheduler claims up to 48 rows with a one-minute notification cooldown and four concurrent sends. Watch failed sends and queue age. If a notification is missed just after a daily sweep, unattended recovery can take a day or longer under backlog. The local poller remains independent. [Release instructions](../DEPLOYMENT.md#vercel-release)

Each delivery reuses the checksum-verified PDF for up to four batches, starting no new batch after 20 seconds of elapsed delivery time. Each batch must independently acquire its lease and commit pages and vectors. The parser admits two concurrent subprocesses per Python process. The BGE adapter serializes inference and retains only a copy of the pooled token instead of keeping entire arrays alive.

## Local stress run

Run `python -m benchmark.stress` from `backend` with the backend dependencies and `psutil` installed. This command uses fictional PDFs, the actual parser and the hosted BGE adapter. It does not publish jobs or write database rows. First use downloads pinned weights. A separate run below covers persistence.

| PDF | Pages per worker | Workers | Total batches | Elapsed (s) | Slowest batch (s) | Sampled peak MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Text | 100 | 1 | 13 | 22.48 | 2.00 | 282 |
| Text | 300 | 1 | 38 | 33.83 | 2.94 | 285 |
| Text | 100 | 2 | 26 | 6.58 | 0.58 | 342 |
| Ruled tables | 150 | 1 | 19 | 27.58 | 2.14 | 291 |
| Embedded image, 50,458,121 bytes | 100 | 1 | 13 | 30.00 | 2.56 | 434 |
| English image-only scan | 100 | 1 | 100 | 144.69 | 2.16 | 339 |

On a Windows development machine the first uncached BGE embedding took 16.203 seconds, including model download and initialization. Sampled peak RSS was 205 MiB at that point. The document runs used the warmed model. Memory is the sampled sum of parent and child resident sets, which can count shared memory twice. The concurrency run shares one input buffer. Input preparation, network transfer and queue delivery are outside the table timings. Each row is one observation under variable machine load. Do not infer scaling or a production service guarantee from these numbers.

The scan repeats one synthetic English page. The large file uses a large image alongside digital text. Complex scans, mixed languages, compressed graphics and dense layouts can behave differently. Vercel cold-start latency and peak memory still require separate deployment telemetry.

A separate run inserted a synthetic 100-page text document and job on an isolated Neon branch, invoked the real worker with simulated queue transport and checked the final database state. Four deliveries completed in 43.94 seconds. The document reached Ready with 100 pages and 100 non-null vectors. The test removed its temporary account and document. This run excludes browser upload, actual Vercel scheduling and transport.

## Guardrails

- Upload starts, retries, manual resumes, page renders and checkout requests have separate account limits alongside the IP and account windows.
- Chat evidence, recent history and summary notes screen common instruction overrides. Source PDFs remain unchanged. This heuristic can miss novel attacks or omit legitimate discussion of prompts. Review the cited page before acting on an answer.
- Test checkout failures, duplicate delivery, expired leases and cancellation on an isolated database. Keep live billing disabled until the complete provider flow has been verified.
