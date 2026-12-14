# Prüfungen wiederholen

## Das öffentliche Patch-Image prüfen

Der GitHub-Release `clock-474231f90fc02e28fadfcd3a76c448878e6ac231` gehört zum folgenden GHCR-Manifest. Die Befehle prüfen das Image und seine SBOM samt Signatur, GitHub-Workflow, Paketversion und Digest. Voraussetzung sind Bash, Cosign 3 und jq. [Renovate-PR](https://github.com/mbuechner/digestwerk/pull/8) · [Publisher-Lauf](https://github.com/mbuechner/digestwerk/actions/runs/49233590080)

```bash
digest=sha256:e66fa59c2ce225a7d479e3f46b9fc6d7a6812c70be798e84ad07766aa9487615
image="ghcr.io/mbuechner/digestwerk/clock@$digest"
identity=(--certificate-identity https://github.com/mbuechner/digestwerk/.github/workflows/delivery.yml@refs/heads/main
          --certificate-oidc-issuer https://token.actions.githubusercontent.com
          --certificate-github-workflow-repository mbuechner/digestwerk)
cosign verify "${identity[@]}" "$image" >/dev/null
cosign verify-attestation "${identity[@]}" --type cyclonedx "$image" |
  jq -se --arg sha "${digest#sha256:}" '
    any(.. | objects | .payload? | strings | @base64d | fromjson;
        any(.subject[]; .digest.sha256 == $sha) and
        any(.predicate.components[]; .purl == "pkg:npm/ms@2.1.3") and
        any(.predicate.components[]; (.purl // "") | startswith("pkg:apk/")))'
```

```bash
cid=$(podman run -d --rm --read-only --cap-drop=ALL --user 12345:0 -p 127.0.0.1::8080 "$image")
trap 'podman rm -f "$cid" >/dev/null' EXIT
addr=$(podman port "$cid" 8080/tcp)
curl -fsS --retry 8 --retry-connrefused "http://$addr/ready"
curl -fsS "http://$addr/" | jq -e '.library == "2.1.3" and .minute == 60000'
```

GitHub kann denselben Digest jederzeit erneut scannen. Der Aufruf lädt aktuelle Trivy-Daten und speichert SBOM und Bericht für 30 Tage als Actions-Artefakt.

```bash
gh workflow run clock.yml -R mbuechner/digestwerk -f digest="$digest"
```

## Die vier Abnahmefälle nachspielen

Der manuelle Lauf startet eine isolierte OCI-Registry und echte Podman-Pods. Der wiederkehrende HIGH-Befund kommt aus einem festen Testbericht. Der optionale Schalter `live_patch` prüft die Patch-Freigabe gegen die heutige Trivy-Datenbank.

```bash
gh workflow run platform-tests.yml -R mbuechner/digestwerk -f live_patch=true
# Oder im lokalen Checkout:
python -m unittest discover -s tests -v
python -m tests.registry_acceptance --live-patch
```

Lokal braucht die Registry-Abnahme Python 3.10+, Git, Node/npm, Linux/amd64-Podman, regctl 0.12, Syft 1.57, Trivy 0.77 und Cosign 3.1 im PATH. Das neue Protokoll liegt in `evidence/clock/acceptance.json`.

## Archivierte Signaturen des lokalen Abnahmelaufs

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
