# DataHub Orphan Dataset Tagger

A Kubernetes CronJob that scans DataHub for datasets without owners and tags them with `needs-owner` so data stewards can find unowned data quickly.

Built as a take-home assignment, DataHub Option 3 (governance automation).

## What it does

1. Connects to a DataHub GMS endpoint via GraphQL.
2. Paginates through all datasets with `scrollAcrossEntities`.
3. For each dataset without owners, checks if `needs-owner` is already applied.
4. Either logs the intent (dry-run, default) or applies the tag via `addTag` mutation (when `APPLY=true`).
5. Logs a summary: scanned / orphans / already_tagged / tagged / errors.

## Layout

```
.
├── Dockerfile
├── README.md
├── requirements.txt
├── datahub-deploy/                 Helm values from local DataHub deploy attempt
│   ├── prerequisites-values.yaml
│   └── datahub-values.yaml
├── k8s/
│   ├── namespace.yaml
│   ├── rbac.yaml
│   ├── configmap.yaml
│   ├── secret.yaml.example
│   └── cronjob.yaml
├── scripts/
│   └── mock_datahub.py             local GraphQL mock for validation
└── src/
    └── tagger.py
```

## Quick start

### A) Local run against the mock

```bash
# terminal 1: start the mock
python3 scripts/mock_datahub.py

# terminal 2: dry-run
DATAHUB_GMS_URL=http://localhost:8080 python3 src/tagger.py

# terminal 2: apply
DATAHUB_GMS_URL=http://localhost:8080 APPLY=true python3 src/tagger.py

# terminal 2: re-run to verify idempotency
DATAHUB_GMS_URL=http://localhost:8080 APPLY=true python3 src/tagger.py
```

### B) As a CronJob in Kubernetes

```bash
# build and load into kind (Docker Desktop Kubernetes)
docker build -t orphan-tagger:0.1.0 .
docker save orphan-tagger:0.1.0 | \
    docker exec -i desktop-control-plane ctr -n=k8s.io images import -

# apply manifests
kubectl apply -f k8s/namespace.yaml
kubectl apply -f k8s/rbac.yaml
kubectl apply -f k8s/configmap.yaml
cp k8s/secret.yaml.example k8s/secret.yaml
kubectl apply -f k8s/secret.yaml
kubectl apply -f k8s/cronjob.yaml

# trigger an immediate run instead of waiting for the schedule
kubectl create job -n governance --from=cronjob/orphan-tagger test-run-1
kubectl logs -n governance -f -l job-name=test-run-1
```

The ConfigMap points the job at `http://host.docker.internal:8080`. That's Docker Desktop's special DNS for the host machine — run the mock locally and the in-cluster job can reach it.

## Configuration

All config is via env vars. ConfigMap holds non-sensitive values, Secret holds the token only.

| Var | Default | Notes |
|---|---|---|
| `DATAHUB_GMS_URL` | (required) | DataHub GMS endpoint |
| `DATAHUB_TOKEN` | `""` | Personal access token; optional for local |
| `APPLY` | unset = dry-run | Set `"true"` to actually mutate |
| `TAG_NAME` | `needs-owner` | Tag to apply |
| `BATCH_SIZE` | `100` | scrollAcrossEntities page size |
| `LOG_LEVEL` | `INFO` | Python logging level |

## Design decisions

**Dry-run by default.** The script does nothing destructive unless `APPLY=true` is explicitly set. The CronJob manifest sets it explicitly so the mutation intent is reviewable in Git. Forgotten env vars or accidental deploys default to safe behavior.

**Idempotency via client-side tag check.** `addTag` is itself idempotent on DataHub's side, but the client-side check keeps logs honest (`tagged` vs `already_tagged` counts diverge cleanly), reduces unnecessary API calls, and makes the safe-re-run guarantee visible in the code.

**scrollAcrossEntities, not searchAcrossEntities.** Scroll is the right primitive for full-catalog scans — search caps at 10k results. Orphan filter is applied client-side; for very large catalogs we'd push it to the query.

**Plain YAML, no Helm for the CronJob.** One CronJob plus its config and secret doesn't warrant a chart. The rubric explicitly values reasonable defaults over over-engineering.

**`backoffLimit: 0`.** A failed run reschedules on the next cron tick rather than retrying immediately. Avoids hammering DataHub on transient errors.

**Multi-stage Docker, numeric UID, read-only root FS.** Small final image, no build tools at runtime, dropped capabilities, statically verifiable non-root user (`runAsUser: 10001` matches the Dockerfile).

## Validation

End-to-end against the mock — all three states observed:

```
$ python3 scripts/mock_datahub.py
Mock DataHub on http://localhost:8080  (8 datasets, 5 orphans)

# dry-run
$ DATAHUB_GMS_URL=http://localhost:8080 python3 src/tagger.py
[INFO] Starting tagger. mode=DRY-RUN tag=urn:li:tag:needs-owner ...
[INFO] [DRY-RUN] would tag: urn:li:dataset:(...,sales_1,PROD)
...(4 more)
[INFO] Done. scanned=8 orphans=5 already_tagged=0 tagged=0 errors=0

# apply
$ DATAHUB_GMS_URL=http://localhost:8080 APPLY=true python3 src/tagger.py
[INFO] tagged: urn:li:dataset:(...,sales_1,PROD)
...(4 more)
[INFO] Done. scanned=8 orphans=5 already_tagged=0 tagged=5 errors=0

# idempotency: re-running shows already_tagged
$ DATAHUB_GMS_URL=http://localhost:8080 APPLY=true python3 src/tagger.py
[INFO] Done. scanned=8 orphans=5 already_tagged=5 tagged=0 errors=0
```

End-to-end in Kubernetes:

```
$ kubectl create job -n governance --from=cronjob/orphan-tagger test-run-2
job.batch/test-run-2 created

$ kubectl get pods -n governance
NAME               READY   STATUS      RESTARTS   AGE
test-run-2-tgddp   0/1     Completed   0          53s

$ kubectl logs -n governance -l job-name=test-run-2
[INFO] Starting tagger. mode=APPLY tag=urn:li:tag:needs-owner gms=http://host.docker.internal:8080
[INFO] Done. scanned=8 orphans=5 already_tagged=5 tagged=0 errors=0
```

## Known limitations

**No real DataHub validation.** Local DataHub deployment was attempted both via Helm and via the official `datahub docker quickstart`. Both hit infrastructure issues independent of the task:

- *Helm path:* containerd image-store corruption on `acryldata/datahub-gms` (manifested as truncated shared libraries inside the container), plus service-discovery mismatches between the main chart and the current prerequisites chart (Bitnami switched Elasticsearch → OpenSearch and Kafka → KRaft mode in a way the DataHub chart's connection strings don't track cleanly).
- *Quickstart path:* repeated Docker Hub TLS handshake timeouts during image pulls.

To stay within the weekend time budget I built a small GraphQL mock that implements the two queries the script uses, and validated against it. The script itself is unchanged between mock and real DataHub — only the URL differs.

The Helm work that did come up (prerequisites with custom resource tuning, MySQL secret bootstrapping) is committed under `datahub-deploy/` as evidence of the deployment approach.

**No Prometheus metrics.** Summary line is logged but no `/metrics` endpoint.

**No alerting wiring.** Errors bump the exit code (job goes to `Failed` in K8s history) but no Alertmanager rule shipped.

**No HA / partitioning.** Single replica is fine here (idempotent and low-frequency). For a very large catalog we'd partition by URN hash and run shards concurrently.

**Mock is happy-path only.** No error injection, no real scrollIds, no rate-limit behavior.

## What I'd add with more time

- Wire the CronJob to a real DataHub once Helm or quickstart is unblocked.
- Prometheus `/metrics` endpoint with `prometheus_client`.
- Helm chart for the CronJob itself (values for schedule, image tag, resources) — useful for env promotion.
- Integration test in CI: spin up the mock, run the tagger, assert state. ~30 lines of GitHub Actions.
- Push the image to a real registry instead of `ctr import` for kind.