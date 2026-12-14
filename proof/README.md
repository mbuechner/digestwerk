# Signaturen des lokalen Abnahmelaufs

[run.json](run.json) enthält Git-Revisionen, vier Image-Digests und die HTTP-Antwort nach dem Rollback. Die Trivy-Datenbank für den Bibliothekspatch hatte den Stand 14.12.2026, 01:16 UTC. [Scan](clock.trivy.json) · [CycloneDX-Inventar](clock.cdx.json)

Die folgenden Bash-Befehle prüfen beide gespeicherten Signaturbundles und vergleichen die signierte SBOM mit der lesbaren Datei. Sie funktionieren nach dem Abbau der lokalen Registry. Für diesen lokalen Nachweis gehört der temporäre öffentliche Schlüssel zum Protokoll. In GitHub Actions prüft der Publisher die GitHub-OIDC-Identität und den Transparenzlog.

```bash
cd proof
DIGEST=$(jq -r '.patched | sub("^sha256:";"")' run.json)
verify=(cosign verify-blob-attestation --key clock.pub --insecure-ignore-tlog --digestAlg sha256 --digest "$DIGEST")
"${verify[@]}" --type cyclonedx --bundle clock.cdx.sigstore.json
"${verify[@]}" --type https://sigstore.dev/cosign/sign/v1 --bundle clock.image.sigstore.json
diff <(jq -S . clock.cdx.json) <(jq -r '.dsseEnvelope.payload' clock.cdx.sigstore.json | base64 -d | jq -S .predicate)
```

Zusätzlich liefen die HTTP-Tests beider Dienste, der strikte Renovate-Preset-Validator und Actionlint 1.7.12. Beim Lint wurden nur die drei dokumentierten `job.workflow_*`-Felder ausgenommen, die diese Linter-Version noch nicht kennt. [GitHub-Kontext des aufgerufenen Workflows](https://docs.github.com/en/actions/reference/workflows-and-actions/contexts#job-context)
