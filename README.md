# Vom Renovate-PR bis zum OpenShift-Pod

[clock](.github/workflows/clock.yml) (Node.js, Port 8080, `/ready`) und [names](.github/workflows/names.yml) (Python, Port 8090, `/health/ready`) nutzen denselben [GitHub-Workflow](.github/workflows/delivery.yml). Das [Renovate-Preset](default.json) erlaubt Digest- und Patch-Merges nach grünen Pflichtchecks. Hauptversionen bleiben zur Durchsicht offen.

Bei `ddbid` gelang der Build vom veröffentlichten Git-Release. Behebbare schwere Befunde stoppten die Freigabe. Am 7. und 8. Dezember 2026 wurde derselbe Digest `215de5c3310d…` gebaut. Hier erhält deshalb schon der gebaute Kandidat einen dauerhaften Registry-Tag. [Referenz-Publisher](https://github.com/mbuechner/ddbid/blob/174357e876373982212175c176eec693d5aa2b79/.github/workflows/docker-publish.yml) · [7. Dezember](https://github.com/mbuechner/ddbid/actions/runs/47771448204) · [8. Dezember](https://github.com/mbuechner/ddbid/actions/runs/48009766122)

## Freigabe und Rückweg

1. Nach dem Merge veröffentlicht der Publisher `<dienst>-<commit>` für die letzte Änderung im Build-Kontext. Das gilt auch für reine Digest-Wechsel im Dockerfile. Er baut vom verifizierten Release-Tag. GHCR bewahrt `candidate-<commit>` unabhängig vom Freigabeergebnis auf.
2. Syft erfasst OS-Pakete und Anwendungsbibliotheken als CycloneDX. Trivy scannt täglich Kandidat und laufende Pod-Digests. **CRITICAL** und **HIGH mit Fix** sperren. Befristete Ausnahmen in [delivery-risks.json](delivery-risks.json) verlangen `service, type, id, package, version, reason, issue, until`. Nach Ablauf sperrt der Befund wieder.
3. Nach HTTP-Probe signiert Cosign Image und SBOM per GitHub-OIDC. Der Publisher verifiziert Release-Labels, Workflow-Identität, Consumer-Repository, SBOM-Inhalt und Subject-Digest. Erst dann zeigt `rolling` auf dieses Manifest. Kandidaten- und Rückzugstags für spätere Prüfungen aufbewahren.
4. OpenShift importiert `rolling` periodisch und beim Release sofort. Import, Deployment-Generation, Replikate, Ready-Pod und tatsächliche `imageID` müssen passen. Erst dann schreibt der Publisher `delivery.example.org/healthy`. Bei einem Fehlrollout pausiert er den Trigger und setzt den Container atomar auf `IMAGE@<healthy>`. Er markiert `withdrawn-<Digesthex>`, stellt `rolling` wieder her und bestätigt Import und Ready-Pod. Weitere Läufe beachten die Sperre und setzen unterbrochene Rollbacks fort. Beim ersten Fehlrollout ohne Vorgänger bleiben die Replikate bis zur Korrektur bei null. [OpenShift-Trigger](https://docs.redhat.com/en/documentation/openshift_container_platform/4.18/html/images/triggering-updates-on-imagestream-changes)

Registry- und Scannerfehler haben bis zu drei Versuche mit 2 und 4 Sekunden Pause. Routinebefunde stehen in Zusammenfassung und Artefakt. Eine Sperre liefert `decision=held`. Pro fortbestehendem Vorfall entsteht ein Issue. Die optionale Actions-Variable `DELIVERY_ASSIGNEE` weist es einmal dem zuständigen GitHub-Konto zu. Änderungen aktualisieren den Text, Erholung schließt das Issue.

## Ausgeführte Abnahme

| Fall | Beobachtung in der lokalen OCI-Registry und in Podman-Pods |
|---|---|
| Nur neuer Digest von `node:24-alpine` | Genau ein zusätzlicher Build. Der neue Digest erreichte den Ready-Pod. |
| Erneute Prüfung desselben Releases | Null zusätzliche Builds. Kandidaten- und Rolling-Digest blieben identisch. |
| Drei Prüfungen mit demselben blockierenden HIGH-Befund | Eine Incident-Erstellung. `rolling` blieb auf der vorherigen Freigabe. |
| Fehlerhafte HTTP-Readiness | Der zuvor gesunde Digest antwortete wieder mit HTTP 200. Der nächste Lauf startete den zurückgezogenen Digest kein zweites Mal. |

Renovate 45.22.0 ermittelte [Bibliothekspatch und Basiswechsel](tests/fixtures/renovate-updates.json). Der Test spielte den vorgeschlagenen Branch nach, prüfte Lockfile und HTTP-Verhalten, mergte ihn und baute vom Git-Tag. Am **14. Dezember 2026** passierte `ms 2.1.2 → 2.1.3` Trivy ohne Ausnahme. Der Pod lieferte vor und nach dem Rollback `"library":"2.1.3"`. Python-Image, SBOM, Scan, Readiness und beide OpenShift-Templates wurden ebenfalls geprüft. [Abnahmeprotokoll](proof/run.json) · [CycloneDX-SBOM](proof/clock.cdx.json)

```sh
python -m unittest discover -s tests -v
python -m tests.registry_acceptance --live-patch
```

Voraussetzungen sind Python 3.10+ und für die Registry-Abnahme zusätzlich Git, Node/npm, Linux/amd64-Podman, regctl 0.12, Syft 1.57, Trivy 0.77 und Cosign 3.1 im PATH. Ohne `--live-patch` steuert ein fester Befundstand die Patch-Freigabe. Neue Nachweise liegen in `evidence/clock/`. [Signaturen offline prüfen](proof/README.md)

**Live offen** sind Renovate-PR und Auto-Merge auf GitHub, GitHub-Release, GHCR/OIDC sowie Import, Trigger und Rollback im Zielcluster. Lokal ersetzten Testadapter die GitHub-Release- und Issue-APIs. Cosign verwendete einen temporären Schlüssel. Der absichtlich blockierende Befund war eine Testvorgabe.

## Ein weiteres Repository anschließen

1. Das Plattform-Repo öffentlich bereitstellen. Beim Fork den Namen in [renovate.json](renovate.json) anpassen. [clock.yml](.github/workflows/clock.yml) in den Consumer nach `.github/workflows/service.yml` kopieren. Für `uses` wörtlich `OWNER/PLATTFORM/.github/workflows/delivery.yml@<Commit-SHA>` einsetzen. Die SHA liefert `gh api repos/OWNER/PLATTFORM/commits/main --jq .sha`. Default-Branch, Dienstname, Build-Kontext (oft `.`), Testbefehl, Port, Pfad und Paketpräfix anpassen. `secrets.OPENSHIFT_KUBECONFIG` an den gleichnamigen Workflow-Parameter übergeben.
2. `renovate.json` mit `{"extends":["github>OWNER/PLATTFORM"]}` anlegen und die Renovate-App für den Consumer aktivieren. GitHub Issues und Auto-Merge einschalten. Auf dem Default-Branch PRs und den Check des Callers vorschreiben (im Beispiel `clock / checks`). Nach dem ersten PR den exakten Checknamen im Ruleset auswählen. [Renovate-Automerge](https://docs.renovatebot.com/key-concepts/automerge/)
3. Im Plattform-Checkout die Manifeste auf den Test-Namespace anwenden. Für `ci.kubeconfig` Cluster-CA, Namespace und den ServiceAccount `delivery-$APP` verwenden. Befristete Tokens mit `oc -n "$NS" create token "delivery-$APP"` ausstellen und vor Ablauf erneuern. Der Runner braucht Zugang zur Cluster-API.

```bash
REPO=owner/consumer APP=api NS=api-test
IMAGE="ghcr.io/${REPO,,}/$APP"
oc process --local -f openshift/app.yaml -p NAME="$APP" -p IMAGE="$IMAGE" \
  -p PORT=8080 -p READY_PATH=/ready | oc -n "$NS" apply -f -
oc process --local -f openshift/access.yaml -p NAME="$APP" | oc -n "$NS" apply -f -
base64 -w0 < ./ci.kubeconfig | gh secret set OPENSHIFT_KUBECONFIG --repo "$REPO"
```

4. Den Caller auf dem Default-Branch starten. Nach dem ersten Kandidaten-Push das GHCR-Paket auf **Public** stellen und den Lauf erneut starten. Der Publisher prüft den anonymen Pull vor der Promotion. Paket-Schreibzugriff auf den Publisher begrenzen. Diese Bash-Befehle zeigen Import und laufenden Pod und starten einen erneuten Digest-Scan.

```sh
DIGEST=$(oc -n "$NS" get istag "$APP:rolling" -o jsonpath='{.image.metadata.name}')
oc -n "$NS" get pods -l "app.kubernetes.io/instance=$APP" \
  -o custom-columns='POD:.metadata.name,READY:.status.containerStatuses[0].ready,IMAGEID:.status.containerStatuses[0].imageID'
gh workflow run service.yml --repo "$REPO" -f "digest=$DIGEST"
```
