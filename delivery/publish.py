"""Reconcile one service under the per-service GitHub Actions concurrency lock."""

import json
import os
import tempfile
from pathlib import Path

from .audit import Inspector, smoke
from .cluster import Cluster
from .release import Release, build_image, candidate
from .tools import Failure, Registry, digest, retry, run


class Superseded(Exception):
    """A newer source revision owns promotion and incident transitions."""


def summary(message):
    print(message, flush=True)
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(path, "a", encoding="utf-8") as file:
            file.write(message + "\n\n")


def finish_rollback(registry, cluster, bad, healthy):
    registry.tag(bad, "withdrawn-" + bad[7:])
    if healthy:
        # hold() has already disabled the trigger and pinned the pod template.
        registry.tag(healthy, "rolling")
        cluster.activate(healthy)
    cluster.record(healthy)


def recover(registry, cluster):
    healthy, pending = cluster.state()
    if pending:
        finish_rollback(registry, cluster, pending, healthy)
    return healthy


def verify_in_registry(value, registry, audit, approve, current):
    if not current():
        raise Superseded
    if registry.lookup("withdrawn-" + value[7:]):
        return [f"Kandidat `{value}` bleibt zurückgezogen. Korrigierten Stand mergen."]
    if findings := audit.scan(value):
        return [f"Freigabe für `{value}` gesperrt. Paket aktualisieren oder befristete Ausnahme prüfen.", *findings]
    if registry.lookup("verified") == value:
        audit.verify(value)
    else:
        approve(value)
        if not current():
            raise Superseded
        registry.tag(value, "verified")
    summary(f"GHCR bestätigt `{registry.image}:verified` auf `{value}` mit Image-Signatur und CycloneDX-Attestierung.")
    return []


def reconcile(value, registry, cluster, audit, approve, current, log=summary):
    healthy = recover(registry, cluster)
    running = cluster.running()
    active = []
    for deployed in sorted(running):
        issues = audit.scan(deployed)
        if issues:
            active.extend([f"Laufendes Image `{registry.ref(deployed)}`", *issues])
    log("Laufende Pod-Digests: " + (", ".join(sorted(running)) or "keiner"))
    if not current():
        raise Superseded
    findings = audit.scan(value)
    rolling = registry.lookup("rolling")

    def withdraw(reason):
        cluster.hold(value, healthy)
        finish_rollback(registry, cluster, value, healthy)
        return [reason, f"Zurückgezogen: `{value}`. Letzter gesunder Digest: `{healthy or 'noch keiner'}`.",
                "Pod-Ereignisse und Readiness prüfen und einen korrigierten Stand mergen."]

    if registry.lookup("withdrawn-" + value[7:]):
        if rolling == value and healthy and healthy != value:
            return withdraw("Zurückgezogener Digest wurde erneut am Rolling-Tag gefunden.") + active
        return [f"Kandidat `{value}` bleibt zurückgezogen. Korrigierten Stand mergen.", *active]
    if findings:
        if rolling == value and healthy != value and healthy:
            return withdraw("Neue Befunde während eines unvollständigen Rollouts.") + findings + active
        return [f"Freigabe für `{value}` gesperrt. Paket aktualisieren oder befristete Ausnahme prüfen.",
                *findings, *active]
    if rolling == value and healthy == value:
        cluster.wait_ready(value)
        log(f"Bestätigt: Rolling-Tag, Deployment und Ready-Pod verwenden `{value}`.")
        return active

    approve(value)
    if not current():
        raise Superseded
    registry.tag(value, "rolling")
    try:
        cluster.activate(value)
    except Failure as exc:
        return withdraw(str(exc)) + active
    cluster.record(value)
    log(f"Ausgeliefert: Rolling-Tag und Ready-Pod mit geprüfter imageID für `{value}`.")
    return []


class Incidents:
    def __init__(self, repo, service):
        self.api = f"repos/{repo}/issues"
        self.marker = f"<!-- delivery/{service}/active -->"
        self.title = f"Auslieferung von {service} braucht einen Eingriff"

    def active(self):
        pages = retry(lambda: run("gh", "api", "--paginate", "--slurp",
                                  self.api + "?state=all&creator=github-actions%5Bbot%5D&per_page=100"))
        return next((issue for page in json.loads(pages) for issue in page
                     if issue["user"]["login"] == "github-actions[bot]" and "pull_request" not in issue
                     and (issue["body"] or "").startswith(self.marker + "\n")), None)

    def write(self, method, data, number=None):
        url = self.api if number is None else f"{self.api}/{number}"
        # Never blindly retry an issue creation after a lost response.
        run("gh", "api", "--method", method, url, "--input", "-", stdin=json.dumps(data))

    def sync(self, problems, run_url):
        issue = self.active()
        if not problems:
            if issue:
                body = issue["body"].replace(self.marker, "<!-- delivery/resolved -->", 1)
                self.write("PATCH", {"state": "closed", "body": body}, issue["number"])
            return
        details = list(dict.fromkeys(problems))
        facts = "\n".join(f"- {p}" for p in details[:30])
        if len(details) > 30:
            facts += f"\n- {len(details) - 30} weitere Einträge im Prüfbericht."
        body = f"{self.marker}\n{facts}\n\n[Lauf und Prüfberichte]({run_url})"
        if not issue:
            data = {"title": self.title, "body": body}
            if assignee := os.environ.get("DELIVERY_ASSIGNEE"):
                data["assignees"] = [assignee]
            self.write("POST", data)
        elif issue["body"].rsplit("\n\n", 1)[0] != body.rsplit("\n\n", 1)[0]:
            self.write("PATCH", {"body": body}, issue["number"])


def publish():
    repo = os.environ["GITHUB_REPOSITORY"]
    service = os.environ["SERVICE"]
    registry = Registry(f"ghcr.io/{repo.lower()}/{service}")
    output = Path("evidence").resolve()
    output.mkdir(exist_ok=True)
    source = Path("source").resolve()
    exceptions = source / "delivery-risks.json"
    risks = json.loads(exceptions.read_text(encoding="utf-8")) if exceptions.exists() else []
    audit = Inspector(registry, output, os.environ["APP_PURL"], [r for r in risks if r["service"] == service], summary)
    historical = os.environ.get("AUDIT_DIGEST")
    if historical:
        value = digest(historical)
        audit.inventory(value)
        audit.scan(value)
        summary("Historische Digestprüfung abgeschlossen. Befunde stehen im Scanbericht.")
        return []

    registry_only = os.environ.get("REGISTRY_ONLY") == "true"
    cluster = Cluster(service, registry)
    config = Path(os.environ["KUBECONFIG"])
    configured = config.is_file() and config.stat().st_size > 0
    if configured and not registry_only:
        # Finish an interrupted rollback even if today's build or scanner fails.
        recover(registry, cluster)
    release = Release(source, os.environ["CONTEXT"], service, os.environ["DEFAULT_BRANCH"], repo)
    with tempfile.TemporaryDirectory() as temp:
        root = release.checkout(Path(temp) / "release")
        value, built = candidate(registry, release.sha, lambda target: build_image(root, target, release),
                                 new_release=release.created)
    summary(f"Release `{release.tag}` · {'gebaut' if built else 'wiederverwendet'} · `{registry.ref(value)}`")
    registry.check_release(value, release)
    sbom = audit.inventory(value)
    def approve(target):
        registry.require_public(target)
        retry(lambda: run("docker", "pull", "--platform=linux/amd64", registry.ref(target)))
        smoke("docker", registry.ref(target), int(os.environ["PORT"]), os.environ["READY_PATH"])
        audit.sign(target, sbom)

    if registry_only:
        return verify_in_registry(value, registry, audit, approve, release.current)
    if not configured:
        audit.scan(value)
        raise Failure("OPENSHIFT_KUBECONFIG für den Dienst konfigurieren")
    return reconcile(value, registry, cluster, audit, approve, release.current)


def main():
    historical = os.environ.get("AUDIT_DIGEST")
    try:
        problems = publish()
    except Superseded:
        summary("Neuerer Quellstand vorhanden. Der nächste Lauf entscheidet über Freigabe und Incident.")
        problems = None
    except (Failure, OSError, ValueError, KeyError) as exc:
        if historical:
            raise
        problems = [f"Prüfung unterbrochen: {exc}", "Laufprotokoll prüfen und die Auslieferung erneut starten."]
    if historical:
        decision = "audited"
    elif problems is None:
        decision = "superseded"
    else:
        url = f"https://github.com/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
        if problems:
            summary("### Eingriff erforderlich\n" + "\n".join(f"- {p}" for p in problems))
        Incidents(os.environ["GITHUB_REPOSITORY"], os.environ["SERVICE"]).sync(problems, url)
        decision = "held" if problems else ("verified" if os.environ.get("REGISTRY_ONLY") == "true" else "healthy")
    if path := os.environ.get("GITHUB_OUTPUT"):
        with open(path, "a", encoding="utf-8") as file:
            file.write(f"decision={decision}\n")


if __name__ == "__main__":
    main()
