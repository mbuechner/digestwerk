# Digestwerk

Ein Release, ein Kandidat, ein Digest. Renovate pflegt `tag@sha256` in allen externen `FROM`-Zeilen. GitHub Actions baut den veröffentlichten Git-Release. GHCR bewahrt den Kandidaten auch dann auf, wenn Trivy die Freigabe stoppt. So braucht der nächste Scan keinen neuen Build. Die Idee stammt aus zwei `ddbid`-Läufen, die an zwei Tagen denselben Digest bauten. [Erster Lauf](https://github.com/mbuechner/ddbid/actions/runs/47771448204) · [Zweiter Lauf](https://github.com/mbuechner/ddbid/actions/runs/48009766122)

Lokal starten und in einem zweiten Terminal mit `curl http://localhost:8080/` die ausgelieferte Bibliotheksversion abfragen.

```sh
podman run --rm -p 127.0.0.1:8080:8080 ghcr.io/mbuechner/digestwerk/clock:verified
```

## Was passiert hier?

```mermaid
flowchart TD
  PR[Renovate-PR] --> CI{Pflichtchecks grün?}
  CI -->|Digest oder Patch · Auto-Merge| R[Merge und Git-Release]
  CI -->|Hauptversion| H[Manuelles Review]
  H -->|freigegeben| R
  R --> C[GHCR-Kandidat aus Release bauen oder wiederverwenden]
  C --> G{Syft-SBOM und Trivy-Scan}
  S[Täglicher Rescan von Kandidat und laufenden Pods] --> G
  G -->|Blocker| I[Ein Issue pro Vorfall]
  G -->|frei| A[HTTP-Probe · Cosign signieren und verifizieren]
  A -->|Demo| V[GHCR verified]
  A -->|Mit Zielcluster| T[GHCR rolling]
  T --> IS[ImageStream-Import und Deployment-Trigger]
  IS --> P{Pod ready und imageID korrekt?}
  P -->|Ja| OK[Gesunden Digest speichern]
  P -->|Nein| RB[Trigger pausieren · alten Digest herstellen · defekten sperren]
```

`clock` (Node.js, Port 8080, `/ready`) und `names` (Python, Port 8090, `/health/ready`) rufen denselben Workflow auf. Syft erfasst App- und OS-Pakete als CycloneDX. Trivy sperrt **CRITICAL** und **HIGH mit Fix**. HIGH ohne Fix bleibt im Bericht. Eine befristete Ausnahme benennt Dienst, Pakettyp, Befund-ID, Paket, Version, Grund, Ticket und Ablaufdatum. Cosign bindet Image und SBOM per GitHub-OIDC an den Digest. [Workflow](.github/workflows/delivery.yml) · [Risikodatei](delivery-risks.json)

Registry und Scanner haben drei Versuche. Routine landet in der Laufzusammenfassung. Eine anhaltende Sperre aktualisiert dasselbe Issue. Nach der Freigabe schließt der Publisher es. Über `DELIVERY_ASSIGNEE` lässt sich ein zuständiges Konto zuweisen.

## Was lief wirklich?

| Probe | Beobachtung |
|---|---|
| Nur die Basis geändert | Ein neuer Runtime-Digest für `node:24-alpine`, ein Build. Sieben behebbare HIGH-Funde verschwanden. [PR #5](https://github.com/mbuechner/digestwerk/pull/5) · [Build und Freigabe](https://github.com/mbuechner/digestwerk/actions/runs/49233011913) |
| Gleicher Digest, neuer Scan | Das Patch-Release wurde erneut geprüft. Null Builds, gleicher Digest `e66fa59c…`. Auch der historische, gesperrte Kandidat ließ sich bei stabilem Freigabe-Tag scannen. [Erneuter Release-Lauf](https://github.com/mbuechner/digestwerk/actions/runs/49234026027) · [Historischer Scan](https://github.com/mbuechner/digestwerk/actions/runs/49233357816) |
| Wiederkehrender Blocker | Zweiter Lauf, dieselben sieben HIGH-Funde, dasselbe Issue. In der lokalen OCI-Registry blieb `rolling` bei drei Sperren auf dem gesunden Digest. [Wiederholung](https://github.com/mbuechner/digestwerk/actions/runs/49232443260) · [Incident #2](https://github.com/mbuechner/digestwerk/issues/2) |
| Bibliothekspatch | `ms 2.1.2 → 2.1.3` durchlief Auto-Merge, Release und GHCR. Das signierte Image antwortete über HTTP mit `{"minute":60000,"library":"2.1.3"}`. [PR #8](https://github.com/mbuechner/digestwerk/pull/8) · [Release](https://github.com/mbuechner/digestwerk/releases/tag/clock-474231f90fc02e28fadfcd3a76c448878e6ac231) · [Freigabe](https://github.com/mbuechner/digestwerk/actions/runs/49233590080) |
| Fehlerhafter Rollout | Im Podman-Pod kehrte die letzte gesunde `imageID` zurück. HTTP lieferte 200 und der nächste Lauf übersprang den zurückgezogenen Digest. [Alle vier Fälle auf GitHub Actions](https://github.com/mbuechner/digestwerk/actions/runs/49234623395) · [Lokales Protokoll](proof/run.json) |

Die Live-PRs erzeugte die selbst gehostete Renovate-CLI. Beide GHCR-Images wurden anonym geladen und mit Cosign verifiziert. Der Zielcluster bleibt offen. ImageStream-Import, Deployment-Trigger und Rollback auf echtem OpenShift stehen aus. [Python-Freigabe](https://github.com/mbuechner/digestwerk/actions/runs/49232394701) · [Prüfungen wiederholen](proof/README.md)

## Ein weiteres Repository anschließen

1. Einen der Caller nach `.github/workflows/service.yml` kopieren. `uses` auf die unten stehende SHA setzen. Dienstname, Standardbranch, Build-Kontext, Testbefehl, Port, Readiness-Pfad und Paket-URL-Präfix anpassen. Das Beispiel baut für `linux/amd64`. [Node.js-Caller](.github/workflows/clock.yml) · [Python-Caller](.github/workflows/names.yml)

   ```yaml
   uses: mbuechner/digestwerk/.github/workflows/delivery.yml@7e48df2b2f191fb5dbe00f4e831a1635a78dc388
   ```

2. Externe Builder und Laufzeit-Images mit `tag@sha256:…` pinnen. `renovate.json` mit `{"extends":["github>mbuechner/digestwerk"]}` anlegen. Den Consumer im bestehenden Renovate-Runner oder in der App freischalten. Das Preset erlaubt Auto-Merge für Dockerfile, npm und Python-Requirements. Weitere Paketmanager lassen sich nach eigenen Pflichtchecks ergänzen. [Preset](default.json) · [Renovate-App](https://github.com/apps/renovate)
3. GitHub Issues und Auto-Merge einschalten. Auf dem Standardbranch PRs und den Caller-Check verlangen, etwa `clock / checks`. Für den ersten Registry-Lauf die Repository-Variable `DIGESTWERK_REGISTRY_ONLY=true` setzen. Den Caller starten und das GHCR-Paket für anonyme Pulls freigeben.
4. Für den Rollout Namespace, Manifeste und dienstbezogenes Secret einrichten, dann den Registry-Modus ausschalten. [OpenShift-Befehle und Rückweg](openshift/README.md) · [KI-Prompt für andere Projekte](PROMPT.md)
