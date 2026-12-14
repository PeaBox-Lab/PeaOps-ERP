# Releasing PeaOps

Releases are cut by pushing a `v*` tag. `.github/workflows/release.yml`
then runs the full test + security workflows and packages:

| Artifact | Purpose |
|---|---|
| `PeaOps-<tag>.zip` | Source release archive (secrets, certs, backups, logs and dumps excluded) |
| `PeaOps-<tag>.zip.sha256` | SHA-256 checksums of the zip and SBOM |
| `PeaOps-<tag>.spdx.json` | SPDX SBOM of the repository contents |
| `*.sigstore.json` | Cosign keyless signature bundles for the zip, SBOM and checksums |
| GitHub build-provenance attestations | Attached to the zip and SBOM (verify with `gh attestation verify`) |

Signing is keyless (Sigstore OIDC from GitHub Actions — no long-lived
signing keys to manage or leak), and the workflow **verifies every
signature in-CI before publishing**; a bad signature fails the release.

## Verify a downloaded release

```bash
TAG=v0.8.2   # the release you downloaded
gh release download "$TAG" --repo PeaBox-Lab/PeaOps-ERP --dir verify && cd verify

# 1. Checksums
sha256sum -c "PeaOps-$TAG.zip.sha256"

# 2. Cosign signature (keyless; identity must be this repo's release workflow)
cosign verify-blob \
  --bundle "PeaOps-$TAG.zip.sigstore.json" \
  --certificate-identity-regexp "https://github.com/PeaBox-Lab/PeaOps-ERP/.*" \
  --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
  "PeaOps-$TAG.zip"

# 3. Build provenance attestation
gh attestation verify "PeaOps-$TAG.zip" --repo PeaBox-Lab/PeaOps-ERP
```

All three must pass before you deploy an archive. If any fails, treat the
download as compromised — re-download or report it; do not install it.

## Cut a release

1. Land changes on `main`, green CI.
2. `git tag vX.Y.Z && git push origin vX.Y.Z`
3. Watch the Release workflow: tests + security gates, then packaging,
   SBOM, signing, verification, publish.
4. Update `CHANGELOG.md` with the release notes section (pre-draft in
   Unreleased while merging, rename on tag day).

Rollback of a bad release: see `UPGRADE_AND_ROLLBACK.md`.
