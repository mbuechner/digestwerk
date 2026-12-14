"""python -m tests.registry_acceptance — isolated Git, OCI registry and Podman pods."""

import argparse
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

from delivery.audit import Inspector, evaluate, smoke
from delivery.cluster import RolloutFailure
from delivery.publish import reconcile
from delivery.release import Release, candidate
from delivery.tools import Registry, run
from tests.test_delivery import FINDING, MemoryIssues, report


ROOT = Path(__file__).resolve().parents[1]
UPDATES = json.loads((ROOT / "tests/fixtures/renovate-updates.json").read_text())
REGISTRY = "docker.io/library/registry:2.8.3@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373"
local_http = build_opener(ProxyHandler({})).open


class LocalRelease(Release):
    """Only GitHub's published-release record is substituted. Git tags are real."""
    def __init__(self, source, origin, published):
        super().__init__(source, "app", "clock", "main", "acceptance/clock")
        self.origin = origin
        self.published = published

    def metadata(self):
        return self.tag in self.published

    def create(self):
        run("git", "tag", self.tag, self.sha, cwd=self.origin)
        self.published.add(self.tag)


class PodCluster:
    """Local substitute for ImageStream import and the Deployment controller."""
    def __init__(self, registry):
        self.registry = registry
        self.healthy = self.pending = self.bad_probe = self.pod = None
        self.attempts = []

    def state(self):
        return self.healthy, self.pending

    def running(self):
        if not self.pod:
            return set()
        obj = json.loads(run("podman", "inspect", self.container))[0]
        ref = obj["Config"]["Image"]
        value = ref.split("@")[-1]
        assert ref == self.registry.ref(value), ref
        # Podman may locally recompress layers. The running image config must
        # still be exactly the config referenced by the requested OCI manifest.
        assert obj["Image"].removeprefix("sha256:") == self.registry.config_digest(value)[7:], obj["Image"]
        return {value}

    def read(self, path):
        with local_http("http://" + self.address + path, timeout=3) as reply:
            return json.load(reply)

    def stop(self):
        if self.pod:
            run("podman", "pod", "rm", "-f", self.pod)
            self.pod = None

    def activate(self, value):
        assert self.registry.lookup("rolling") == value
        self.stop()
        self.attempts.append(value)
        ref = self.registry.ref(value)
        run("podman", "pull", "--tls-verify=false", ref)
        self.pod = run("podman", "pod", "create", "-p", "127.0.0.1::8080")
        self.container = run("podman", "run", "-d", "--pod", self.pod, "--read-only",
                             "--user", "54321:0", "--cap-drop=ALL", ref)
        infra = run("podman", "pod", "inspect", "--format", "{{.InfraContainerID}}", self.pod)
        self.address = run("podman", "port", infra, "8080/tcp").splitlines()[0]
        self.wait_ready(value)

    def wait_ready(self, value):
        assert self.running() == {value}
        path = "/wrong-path" if value == self.bad_probe else "/ready"
        for _ in range(10):
            try:
                if self.read(path)["ready"]:
                    return
            except OSError:
                time.sleep(0.25)
        raise RolloutFailure(f"HTTP-Readiness {path} für {value} fehlgeschlagen")

    def hold(self, bad, healthy):
        self.pending = bad
        assert self.healthy == healthy

    def record(self, healthy):
        self.healthy, self.pending = healthy, None


class FixedDatabase:
    """A repeatable advisory feed, independent of today's separately recorded Trivy scan."""
    def __init__(self):
        self.blocked = None

    def scan(self, value):
        data = report([FINDING] if value == self.blocked else [])
        return evaluate(data, [], date.today())[0]


def exercise(temp, registry, cluster, live_patch):
    origin, source = temp / "origin", temp / "source"
    run("git", "init", "-b", "main", str(origin))
    for key, value in [("user.email", "test@example.invalid"), ("user.name", "Acceptance"),
                       ("core.autocrlf", "false"), ("commit.gpgsign", "false"), ("tag.gpgsign", "false")]:
        run("git", "config", key, value, cwd=origin)
    app = origin / "app"
    shutil.copytree(ROOT / "services/clock", app, ignore=shutil.ignore_patterns("node_modules"))
    (origin / ".gitignore").write_text("node_modules/\n")
    npm = shutil.which("npm.cmd") or "npm"
    # Replay the captured proposals even after Renovate updates the demo itself.
    base_update, update = UPDATES["base"], UPDATES["library"]
    dockerfile = app / "Dockerfile"
    baseline = f"FROM {base_update['depName']}:{base_update['currentValue']}@{base_update['currentDigest']}"
    content, count = re.subn(r"^FROM docker\.io/library/node:\S+$", baseline, dockerfile.read_text(), flags=re.M)
    assert count == 1
    dockerfile.write_text(content)
    run(npm, "install", "--package-lock-only", "--save-exact", "--ignore-scripts", "--no-audit",
        update["depName"] + "@" + update["currentValue"], cwd=app)

    def commit(message):
        run("git", "add", ".", cwd=origin)
        run("git", "commit", "-m", message, cwd=origin)

    commit("Initial maintained source")
    run("git", "clone", "--no-local", str(origin), str(source))
    published, builds = set(), []
    evidence = ROOT / "evidence" / "clock"
    evidence.mkdir(parents=True, exist_ok=True)
    actual = Inspector(registry, evidence, "pkg:npm/ms@", [], print)
    feed, incidents = FixedDatabase(), MemoryIssues()
    prefix = str(temp / "acceptance")
    os.environ["COSIGN_PASSWORD"] = uuid.uuid4().hex
    run("cosign", "generate-key-pair", "--output-key-prefix", prefix)
    shutil.copyfile(prefix + ".pub", evidence / "acceptance.pub")
    signing_config = str(temp / "local-signing.json")
    run("cosign", "signing-config", "create", "--out", signing_config)

    def build(target, root, release):
        labels = [arg for key, value in release.labels().items() for arg in ("--label", f"{key}={value}")]
        run("podman", "build", "--platform=linux/amd64", "--format=oci",
            *labels, "-t", target, str(root))
        run("podman", "push", "--tls-verify=false", target)
        builds.append(release.sha)

    def stage():
        run("git", "fetch", "origin", "main", cwd=source)
        run("git", "checkout", "--detach", "FETCH_HEAD", cwd=source)
        release = LocalRelease(source, origin, published)
        with tempfile.TemporaryDirectory(dir=temp) as tree:
            root = release.checkout(Path(tree) / "release")
            value, _ = candidate(registry, release.sha, lambda target: build(target, root, release),
                                 new_release=release.created)
            registry.check_release(value, release)
        return release, value

    def deliver(release, value, scanner=feed):
        def approve(target):
            ref = registry.ref(target)
            run("podman", "pull", "--tls-verify=false", ref)
            smoke("podman", ref, 8080, "/ready", uid=54321)
            sbom = actual.inventory(target)
            actual.sign(target, sbom,
                        signing=["--allow-http-registry", "--key", prefix + ".key", "--signing-config", signing_config],
                        verification=["--allow-http-registry", "--key", prefix + ".pub", "--insecure-ignore-tlog"])
        problems = reconcile(value, registry, cluster, scanner, approve, release.current, log=print)
        incidents.sync(problems, "http://localhost/acceptance")
        return problems

    def independent_scan(value):
        # A new Actions run starts with an empty in-process scan cache.
        actual.results.clear()
        actual.scan(value)
        path = evidence / (value[7:] + ".trivy.json")
        return json.loads(path.read_bytes())["CreatedAt"]

    release, initial = stage()
    assert not deliver(release, initial) and cluster.read("/")["library"] == "2.1.2"
    assert base_update["currentDigest"] in dockerfile.read_text()
    dockerfile.write_text(dockerfile.read_text().replace(base_update["currentDigest"], base_update["newDigest"]))
    commit("Renovate base digest, same tag")
    assert run("git", "diff", "--name-only", "HEAD^", "HEAD", cwd=origin) == "app/Dockerfile"
    release, base = stage()
    assert len(builds) == 2 and base != initial and not deliver(release, base)
    first_scan = independent_scan(base)
    release, same = stage()
    assert same == base and not deliver(release, same) and len(builds) == 2
    second_scan = independent_scan(same)
    assert first_scan != second_scan and len(builds) == 2
    print("PASS Basis-Update: ein Build. Erneute Prüfung: null zusätzliche Builds.", flush=True)

    branch = update["branchName"]
    run("git", "switch", "-c", branch, cwd=origin)
    run(npm, "install", "--save-exact", "--ignore-scripts", "--no-audit",
        update["depName"] + "@" + update["newValue"], cwd=app)
    lock = json.loads((app / "package-lock.json").read_text())
    assert lock["packages"]["node_modules/ms"]["integrity"] == update["newDigest"]
    run(npm, "ci", "--ignore-scripts", "--no-audit", cwd=app)
    run(npm, "test", cwd=app)
    commit("Update dependency ms to v2.1.3")
    pr_head = run("git", "rev-parse", "HEAD", cwd=origin)
    run("git", "switch", "main", cwd=origin)
    run("git", "merge", "--no-ff", branch, "-m", "Merge tested library patch", cwd=origin)
    release, patched = stage()
    feed.blocked = patched
    for _ in range(3):
        repeated_release, reused = stage()
        assert reused == patched
        assert deliver(repeated_release, reused) and registry.lookup("rolling") == base
    assert incidents.writes == ["POST"] and len(builds) == 3
    print("PASS Drei blockierte Prüfungen: Rolling-Digest konstant, ein Incident.", flush=True)
    feed.blocked = None
    problems = deliver(release, patched, actual if live_patch else feed)
    assert not problems, problems
    assert cluster.running() == {patched} and cluster.read("/")["library"] == "2.1.3"
    live_findings = actual.scan(patched)
    trace = {"branch": branch, "pr_head": pr_head, "release_commit": release.sha, "release_tag": release.tag,
             "initial": initial, "base_update": base, "patched": patched, "delivered_http": cluster.read("/"),
             "unchanged_rescan": {"digest": base, "trivy_scans": [first_scan, second_scan], "new_builds": 0},
             "real_scan_blockers": live_findings, "patch_gate": "Trivy" if live_patch else "fixture"}
    print("PASS ms 2.1.3: Release-Tag, signiertes Image, SBOM und HTTP-Version geprüft.", flush=True)

    with (app / "server.js").open("a") as server:
        server.write("\n// Candidate for the failing rollout probe.\n")
    commit("New release for rollout drill")
    release, broken = stage()
    cluster.bad_probe = broken
    assert deliver(release, broken)
    assert registry.lookup("rolling") == patched and cluster.running() == {patched}
    assert cluster.read("/")["library"] == "2.1.3"
    attempts = list(cluster.attempts)
    assert deliver(release, broken) and cluster.attempts == attempts and len(builds) == 4
    trace.update(withdrawn=broken, restored=next(iter(cluster.running())), builds=len(builds),
                 notifications_during_persistent_block=1, rollback_http=cluster.read("/"))
    (evidence / "acceptance.json").write_text(json.dumps(trace, indent=2) + "\n", encoding="utf-8", newline="\n")
    print("PASS Rollback: Ready-Pod auf letztem gesunden Digest, erneute Freigabe gesperrt.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-patch", action="store_true", help="Gate the library patch on today's Trivy database")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as work, ExitStack() as cleanup:
        temp = Path(work)
        cid = run("podman", "run", "-d", "-p", "127.0.0.1::5000", REGISTRY)
        cleanup.callback(run, "podman", "rm", "-f", "-v", cid)
        host = run("podman", "port", cid, "5000/tcp").splitlines()[0]
        assert host.startswith("127.0.0.1:")
        os.environ.update(REGCTL_CONFIG=str(temp / "regctl.json"), SYFT_REGISTRY_INSECURE_USE_HTTP="true",
                          TRIVY_INSECURE="true", NO_PROXY="127.0.0.1,localhost," + os.environ.get("NO_PROXY", ""))
        run("regctl", "registry", "set", host, "--tls", "disabled")
        registry = Registry(host + "/acceptance/clock")
        cluster = PodCluster(registry)
        cleanup.callback(cluster.stop)
        exercise(temp, registry, cluster, args.live_patch)


if __name__ == "__main__":
    main()
