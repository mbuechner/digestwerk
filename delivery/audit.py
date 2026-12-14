import base64
import json
import os
import time
from collections import Counter
from datetime import date
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from .tools import Failure, retry, run


def check_sbom(bom, app_purl):
    purls = [item.get("purl", "") for item in bom.get("components", [])]
    if bom.get("bomFormat") != "CycloneDX" or not bom.get("specVersion"):
        raise Failure("Ungültige CycloneDX-SBOM")
    if not any(p.startswith(("pkg:apk/", "pkg:deb/", "pkg:rpm/")) for p in purls):
        raise Failure("SBOM enthält keine Betriebssystempakete")
    if not any(p.startswith(app_purl) for p in purls):
        raise Failure(f"Anwendungsabhängigkeit {app_purl} fehlt in der SBOM")


def evaluate(report, exceptions, today):
    results = report.get("Results", [])
    inventories = {r.get("Class") for r in results if r.get("Packages")}
    if report.get("SchemaVersion") != 2 or not {"os-pkgs", "lang-pkgs"} <= inventories:
        raise Failure("Trivy-Bericht ohne vollständiges OS- und Sprachinventar")
    waivers = {}
    for entry in exceptions:
        if not entry["reason"].strip() or not entry["issue"].startswith("https://"):
            raise Failure("Risikoausnahme braucht Begründung und Ticket")
        key = (entry["type"], entry["id"], entry["package"], entry["version"])
        if date.fromisoformat(entry["until"]) >= today:
            waivers[key] = entry

    blocked, tracked = set(), set()
    counts = Counter()
    for result in results:
        for finding in result.get("Vulnerabilities") or []:
            severity = finding["Severity"]
            counts[severity] += 1
            if severity not in {"HIGH", "CRITICAL"}:
                continue
            key = (result["Type"], finding["VulnerabilityID"], finding["PkgName"], finding["InstalledVersion"])
            fix = finding.get("FixedVersion") or ""
            detail = f"{severity} {key[1]} · {key[0]}/{key[2]} {key[3]} · Fix {fix or 'ausstehend'}"
            if key in waivers:
                waiver = waivers[key]
                tracked.add(f"{detail} · bis {waiver['until']} · {waiver['issue']}")
            elif severity == "CRITICAL" or fix:
                blocked.add(detail)
            else:
                tracked.add(detail)
    return sorted(blocked), sorted(tracked), dict(counts)


class Inspector:
    def __init__(self, registry, evidence, app_purl, exceptions, summary):
        self.registry = registry
        self.evidence = evidence
        self.app_purl = app_purl
        self.exceptions = exceptions
        self.summary = summary
        self.results = {}

    def scan(self, value):
        if value in self.results:
            return self.results[value]
        ref = self.registry.ref(value)
        path = self.evidence / (value[7:] + ".trivy.json")
        retry(lambda: run("trivy", "image", "--image-src", "remote", "--scanners", "vuln",
                          "--list-all-pkgs", "--format", "json", "--output", str(path), ref))
        report = json.loads(path.read_text(encoding="utf-8"))
        blocked, tracked, counts = evaluate(report, self.exceptions, date.today())
        self.summary(f"Scan `{ref}` · {counts}\n" +
                     "\n".join(f"- {item}" for item in [*blocked, *tracked]))
        self.results[value] = blocked
        return blocked

    def inventory(self, value):
        path = self.evidence / (value[7:] + ".cdx.json")
        retry(lambda: run(os.environ.get("SYFT") or "syft", "scan", "registry:" + self.registry.ref(value),
                          "-o", "cyclonedx-json=" + str(path)))
        check_sbom(json.loads(path.read_text(encoding="utf-8")), self.app_purl)
        return path

    def sign(self, value, sbom, *, signing=(), verification=None):
        ref = self.registry.ref(value)
        proof = str(self.evidence / value[7:])
        retry(lambda: run("cosign", "attest", "--yes", *signing, "--type", "cyclonedx", "--predicate", str(sbom),
                          "--bundle", proof + ".cdx.sigstore.json", ref))
        retry(lambda: run("cosign", "sign", "--yes", *signing, "--bundle", proof + ".image.sigstore.json", ref))
        self.verify(value, sbom=sbom, verification=verification)

    def verify(self, value, *, sbom=None, verification=None):
        ref = self.registry.ref(value)
        if verification is None:
            verification = ["--certificate-identity", "https://github.com/" + os.environ["SIGNER_WORKFLOW"],
                            "--certificate-oidc-issuer", "https://token.actions.githubusercontent.com",
                            "--certificate-github-workflow-repository", os.environ["GITHUB_REPOSITORY"]]
        retry(lambda: run("cosign", "verify", *verification, ref))
        raw = retry(lambda: run("cosign", "verify-attestation", *verification, "--type", "cyclonedx", ref))
        expected = json.loads(sbom.read_text(encoding="utf-8")) if sbom else None
        for line in raw.splitlines():
            envelopes = json.loads(line)
            for envelope in envelopes if isinstance(envelopes, list) else [envelopes]:
                statement = json.loads(base64.b64decode(envelope["payload"]))
                subjects = {s["digest"].get("sha256") for s in statement["subject"]}
                if value[7:] in subjects and (expected is None or statement["predicate"] == expected):
                    check_sbom(statement["predicate"], self.app_purl)
                    return
        raise Failure("Signierte SBOM stimmt nicht mit Digest und lokalem Inventar überein")


def smoke(engine, ref, port, path, uid=1000710000):
    cid = run(engine, "run", "--detach", "--read-only", "--cap-drop=ALL", "--user", f"{uid}:0",
              "-p", f"127.0.0.1::{port}", ref)
    try:
        host = run(engine, "port", cid, str(port) + "/tcp").splitlines()[0]
        local = build_opener(ProxyHandler({})).open
        for _ in range(30):
            try:
                with local(f"http://{host}{path}", timeout=2) as reply:
                    if reply.status == 200:
                        return
            except (OSError, URLError):
                pass
            time.sleep(1)
        raise Failure(f"Readiness {path} für {ref} fehlgeschlagen")
    finally:
        run(engine, "rm", "-f", cid)
