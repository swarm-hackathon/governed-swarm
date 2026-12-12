# Lane 5: cloud deploy (read-only)

One Azure Container App, one replica, running `swarm.main ingest` plus `swarm.statusd` (`GET /status` on port 8080). It never runs `--live`; Lane 1 is the only writer.

Live resources (resource group `hack-rg`):

| Resource | Name |
|---|---|
| Container Apps environment (logs to Log Analytics) | `hack-swarm-env` (westus3) |
| Container app | `swarm-ingest` |
| PostgreSQL (spare, not used yet) | `hack-pg-wus-deb067d7` (westus) |

Size: Consumption, 4 vCPU / 8 GiB. The free trial has no dedicated-core quota, so a D4/D8 profile is refused (`WorkloadProfileMaximumCoresConstraint`).

## Secrets (set once, never commit)

```powershell
az containerapp secret set -n swarm-ingest -g hack-rg --secrets "sr-token=<sim token>" "code-url=<SAS link>"
```

The repo is private, so the container doesn't clone it. It downloads a tarball of a commit from our Blob Storage (`hackstdeb067d7`, container `deploy`) through `code-url`: a read-only SAS link to that one blob that expires in 24 h. To ship new code: `git archive` the commit, upload it, mint a new SAS, set `code-url`, restart the revision.

To clone from GitHub instead, add a `gh-token` secret (fine-grained, this repo only, **Contents: read-only**) and a `GH_TOKEN` env var, and drop `CODE_URL`.

## Update the running app

```powershell
az containerapp update -n swarm-ingest -g hack-rg --yaml deploy/containerapp.yaml
az containerapp ingress enable -n swarm-ingest -g hack-rg --type external --target-port 8080 --transport auto
az containerapp logs show -n swarm-ingest -g hack-rg --tail 50
```

On Windows, use the YAML file: `az.cmd` mangles `--args "-c" "..."`.
