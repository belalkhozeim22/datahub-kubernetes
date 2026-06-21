# DataHub Orphan Dataset Tagger

A Kubernetes CronJob that periodically scans DataHub for datasets without owners and tags them with `needs-owner`.

## Status

🚧 Work in progress.

## Documentation

Full README coming as the project develops.

## Pre-install requirements

The DataHub prerequisites chart expects this secret to exist before install:

```bash
kubectl create secret generic mysql-secrets \
  --from-literal=mysql-root-password=<password> \
  -n datahub
```

The password is referenced by the MySQL StatefulSet template. The chart does
not auto-create it.

