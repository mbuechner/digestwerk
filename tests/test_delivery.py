import json
import os
import unittest
from datetime import date
from unittest.mock import Mock, patch

from delivery.audit import check_sbom, evaluate
from delivery.cluster import Cluster, HEALTHY, PARKED, PENDING, TRIGGERS, RolloutFailure, ready
from delivery.publish import Incidents, Superseded, reconcile, verify_in_registry
from delivery.release import candidate
from delivery.tools import CommandError, Failure, Registry, retry


OLD = "sha256:" + "1" * 64
NEW = "sha256:" + "2" * 64
CONFIG = "sha256:" + "3" * 64


def report(vulnerabilities=()):
    return {"SchemaVersion": 2, "Results": [
        {"Type": "alpine", "Class": "os-pkgs", "Packages": [{"Name": "musl"}]},
        {"Type": "npm", "Class": "lang-pkgs", "Packages": [{"Name": "ms"}],
         "Vulnerabilities": list(vulnerabilities)},
    ]}


FINDING = {"Severity": "HIGH", "VulnerabilityID": "TEST-001", "PkgName": "ms",
           "InstalledVersion": "2.1.3", "FixedVersion": "2.1.4"}


class MemoryIssues(Incidents):
    def __init__(self):
        super().__init__("tests/service", "clock")
        self.issue = None
        self.writes = []

    def active(self):
        return self.issue if self.issue and self.marker in self.issue["body"] else None

    def write(self, method, data, number=None):
        self.writes.append(method)
        if method == "POST":
            self.issue = {"number": 1, **data}
        else:
            self.issue.update(data)


class Acceptance(unittest.TestCase):
    def setUp(self):
        self.tags = {"rolling": OLD}
        self.registry = Mock(wraps=Registry("example.test/app"))
        self.registry.image = "example.test/app"
        self.registry.lookup.side_effect = self.tags.get
        self.registry.tag.side_effect = lambda value, tag: self.tags.update({tag: value})
        self.cluster = Mock()
        self.cluster.state.return_value = (OLD, None)
        self.cluster.running.return_value = {OLD}
        self.audit = Mock()
        self.audit.scan.return_value = []
        self.approve = Mock()

    def reconcile(self):
        return reconcile(NEW, self.registry, self.cluster, self.audit, self.approve, lambda: True,
                         log=lambda _: None)

    def test_candidate_key_survives_failed_gate_and_retry(self):
        builds = []
        def build(target):
            builds.append(target)
            self.tags[target.split(":")[-1]] = NEW
        self.assertEqual(candidate(self.registry, "base-change", build), (NEW, True))
        self.assertEqual(candidate(self.registry, "base-change", build), (NEW, False))
        self.assertEqual(len(builds), 1)

    def test_only_new_release_can_bootstrap_an_unreadable_new_package(self):
        denied = CommandError("regctl", "401 unauthorized")
        self.registry.lookup.side_effect = [denied, NEW, denied]
        build = Mock()
        self.assertEqual(candidate(self.registry, "commit", build, new_release=True), (NEW, True))
        with self.assertRaises(CommandError):
            candidate(self.registry, "commit", build)
        build.assert_called_once()

    def test_persistent_block_is_one_issue_and_never_promoted(self):
        self.audit.scan.side_effect = lambda value: ["HIGH TEST-001 (Fix verfügbar)"] if value == NEW else []
        incidents = MemoryIssues()
        with patch.dict(os.environ, {"DELIVERY_ASSIGNEE": "operator"}):
            for day in range(3):
                incidents.sync(self.reconcile(), f"run/{day}")
        self.assertEqual(incidents.writes, ["POST"])
        self.assertEqual(incidents.issue["assignees"], ["operator"])
        self.assertEqual(self.tags, {"rolling": OLD})
        self.assertEqual(self.audit.scan.call_count, 6)
        self.approve.assert_not_called()
        self.audit.scan.side_effect = lambda value: []
        incidents.sync(self.reconcile(), "run/fixed")
        self.assertEqual(incidents.issue["state"], "closed")
        self.assertEqual(self.tags["rolling"], NEW)

    def test_bad_rollout_restores_healthy_and_quarantines(self):
        self.cluster.activate.side_effect = [RolloutFailure("Readiness"), None]
        self.assertTrue(self.reconcile())
        self.cluster.hold.assert_called_once_with(NEW, OLD)
        self.cluster.record.assert_called_once_with(OLD)
        self.assertEqual(self.tags, {"rolling": OLD, "withdrawn-" + NEW[7:]: NEW})
        self.assertTrue(self.reconcile())
        self.assertEqual(self.approve.call_count, 1)

    def test_interrupted_rollback_finishes_before_next_promotion(self):
        self.cluster.state.return_value = (OLD, NEW)
        self.tags["rolling"] = NEW
        self.assertTrue(self.reconcile())
        self.assertEqual(self.tags["rolling"], OLD)
        self.cluster.activate.assert_called_once_with(OLD)
        self.approve.assert_not_called()

    def test_registry_only_verifies_previous_signature_and_preserves_rolling(self):
        for _ in range(2):
            self.assertEqual(verify_in_registry(NEW, self.registry, self.audit, self.approve, lambda: True), [])
        self.approve.assert_called_once_with(NEW)
        self.audit.verify.assert_called_once_with(NEW)
        self.assertEqual(self.tags, {"rolling": OLD, "verified": NEW})
        self.audit.scan.return_value = ["HIGH TEST-001"]
        self.assertTrue(verify_in_registry(OLD, self.registry, self.audit, self.approve, lambda: True))
        self.assertEqual(self.tags["verified"], NEW)
        self.tags["withdrawn-" + NEW[7:]] = NEW
        self.audit.scan.return_value = []
        self.assertTrue(verify_in_registry(NEW, self.registry, self.audit, self.approve, lambda: True))
        self.approve.assert_called_once()

    def test_running_block_does_not_prevent_remediation(self):
        self.audit.scan.side_effect = lambda value: ["critical in old pod"] if value == OLD else []
        self.assertEqual(self.reconcile(), [])
        self.assertEqual(self.tags["rolling"], NEW)

    def test_overtaken_release_cannot_promote_or_resolve_an_incident(self):
        with self.assertRaises(Superseded):
            reconcile(NEW, self.registry, self.cluster, self.audit, self.approve,
                      Mock(side_effect=[True, False]), log=lambda _: None)
        self.assertEqual(self.tags, {"rolling": OLD})
        self.cluster.record.assert_not_called()


class Evidence(unittest.TestCase):
    def test_policy_tracks_existing_risks_and_expires_waivers(self):
        waiver = {"type": "npm", "id": "TEST-001", "package": "ms", "version": "2.1.3",
                  "issue": "https://example.test/1", "reason": "upstream backport", "until": "2026-12-08"}
        sample = report([FINDING, {**FINDING, "VulnerabilityID": "TEST-002", "FixedVersion": ""}])
        blocked, tracked, _ = evaluate(sample, [waiver], date(2026, 12, 8))
        self.assertEqual((len(blocked), len(tracked)), (0, 2))
        self.assertTrue(evaluate(sample, [waiver], date(2026, 12, 9))[0])
        self.assertTrue(evaluate(report([{**FINDING, "Severity": "CRITICAL", "FixedVersion": ""}]),
                                 [], date.today())[0])
        with self.assertRaises(Failure):
            evaluate({"SchemaVersion": 2, "Results": []}, [], date.today())

    def test_sbom_requires_both_inventories(self):
        bom = {"bomFormat": "CycloneDX", "specVersion": "1.6", "components": [{"purl": "pkg:apk/alpine/a@1"}]}
        with self.assertRaises(Failure):
            check_sbom(bom, "pkg:npm/ms@")
        bom["components"].append({"purl": "pkg:npm/ms@2.1.3"})
        check_sbom(bom, "pkg:npm/ms@")

    def test_pod_requires_imageid_readiness_and_current_generation(self):
        reg = Registry("example.test/app")
        spec = {"containers": [{"name": "app", "image": reg.ref(NEW)}]}
        status = {"observedGeneration": 7, "replicas": 1, "updatedReplicas": 1, "readyReplicas": 1,
                  "availableReplicas": 1}
        dep = {"metadata": {"generation": 7}, "spec": {"template": {"spec": spec}}, "status": status}
        container = {"name": "app", "imageID": "cri-o://" + CONFIG, "state": {"running": {}}}
        pod = {"metadata": {"name": "pod"}, "spec": spec, "status": {"containerStatuses": [container],
               "conditions": [{"type": "Ready", "status": "True"}]}}
        with patch.object(reg, "config_digest", return_value=CONFIG):
            self.assertTrue(ready(dep, [pod], reg, NEW))
            container["imageID"] = reg.ref(OLD)
            with self.assertRaises(Failure):
                ready(dep, [pod], reg, NEW)
            container["imageID"] = reg.ref(NEW)
            pod["status"]["conditions"][0]["status"] = "False"
            self.assertFalse(ready(dep, [pod], reg, NEW))
            status["observedGeneration"] = 6
            self.assertFalse(ready(dep, [pod], reg, NEW))

    def test_rollback_pauses_trigger_and_pins_template_in_one_patch(self):
        cluster = Cluster("clock", Registry("example.test/app"))
        rule = {"from": {"name": "clock:rolling"}, "fieldPath": 'spec.template.spec.containers[?(@.name=="app")].image'}
        dep = {"metadata": {"annotations": {TRIGGERS: json.dumps([rule]), HEALTHY: OLD}}}
        with patch.object(cluster, "deployment", return_value=dep), patch.object(cluster, "oc") as oc:
            cluster.hold(NEW, OLD)
            data = json.loads(oc.call_args.args[-1])
        ann = data["metadata"]["annotations"]
        self.assertEqual(ann[PENDING], NEW)
        self.assertTrue(json.loads(ann[TRIGGERS])[0]["paused"])
        self.assertEqual(data["spec"]["template"]["spec"]["containers"][0]["image"], cluster.registry.ref(OLD))

    def test_registry_outage_is_never_an_absent_candidate(self):
        failures = CommandError("regctl", "503 service unavailable")
        with patch("delivery.tools.run", side_effect=failures) as cmd, patch("delivery.tools.retry", side_effect=lambda op: retry(op, sleep=lambda _: None)):
            build = Mock()
            with self.assertRaises(CommandError):
                candidate(Registry("example.test/app"), "revision", build)
            self.assertEqual(cmd.call_count, 3)
            build.assert_not_called()

    def test_failed_first_deployment_parks_until_a_new_digest_is_imported(self):
        cluster = Cluster("clock", Registry("example.test/app"))
        with patch.object(cluster, "trigger", return_value="[]"), patch.object(cluster, "patch") as patch_dep:
            with patch.object(cluster, "deployment", return_value={"spec": {"replicas": 2}}):
                cluster.hold(NEW, None)
            self.assertEqual(patch_dep.call_args.args[0][PARKED], "2")
            self.assertEqual(patch_dep.call_args.kwargs["replicas"], 0)
            with patch.object(cluster, "deployment", return_value={"metadata": {"annotations": {PARKED: "2"}}}), \
                    patch.object(cluster, "import_digest"), patch.object(cluster, "wait_ready"):
                cluster.activate(OLD)
            self.assertEqual(patch_dep.call_args.kwargs, {"image": "example.test/app@" + OLD, "replicas": 2})
