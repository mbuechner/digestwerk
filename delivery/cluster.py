import json
import time

from .tools import Failure, digest, retry, run


TRIGGERS = "image.openshift.io/triggers"
HEALTHY = "delivery.example.org/healthy"
PENDING = "delivery.example.org/withdrawing"
PARKED = "delivery.example.org/parked-replicas"


class RolloutFailure(Failure):
    pass


def app_image(spec):
    return next(c["image"] for c in spec["containers"] if c["name"] == "app")


def running_digest(pod, registry):
    status = next((c for c in pod.get("status", {}).get("containerStatuses", [])
                   if c["name"] == "app" and c.get("state", {}).get("running") is not None), None)
    if not status:
        return None
    image = app_image(pod["spec"])
    image_id = status["imageID"].split("://")[-1]
    if image.startswith(registry.image + "@"):
        manifest = digest(image.split("@")[-1])
        observed = image_id.split("@")[-1]
        if observed == manifest or observed == registry.config_digest(manifest):
            return manifest
    elif image_id.startswith(registry.image + "@"):
        return digest(image_id.split("@")[-1])
    raise Failure(f"ImageID von Pod {pod['metadata']['name']} passt zu keinem erwarteten Manifest: {image_id}")


def ready(deployment, pods, registry, expected):
    spec, status = deployment["spec"], deployment.get("status", {})
    count = spec.get("replicas", 1)
    if count < 1 or app_image(spec["template"]["spec"]) != registry.ref(expected):
        return False
    if status.get("observedGeneration", 0) < deployment["metadata"]["generation"]:
        return False
    if any(status.get(k, 0) != count for k in ("updatedReplicas", "availableReplicas", "readyReplicas", "replicas")):
        return False
    live = [p for p in pods if not p["metadata"].get("deletionTimestamp")]
    return len(live) == count and all(
        any(c["type"] == "Ready" and c["status"] == "True" for c in p["status"].get("conditions", []))
        and app_image(p["spec"]) == registry.ref(expected) and running_digest(p, registry) == expected
        for p in live
    )


class Cluster:
    def __init__(self, service, registry, timeout=240):
        self.service = service
        self.registry = registry
        self.timeout = timeout

    def oc(self, *args):
        return retry(lambda: run("oc", "--request-timeout=15s", *args))

    def deployment(self):
        return json.loads(self.oc("get", "deployment", self.service, "-o", "json"))

    def pods(self):
        selector = "app.kubernetes.io/instance=" + self.service
        return json.loads(self.oc("get", "pods", "-l", selector, "-o", "json"))["items"]

    def running(self):
        return {value for p in self.pods() if (value := running_digest(p, self.registry))}

    def state(self):
        ann = self.deployment()["metadata"].get("annotations", {})
        return tuple(digest(ann[k]) if ann.get(k) else None for k in (HEALTHY, PENDING))

    def patch(self, annotations, image=None, replicas=None):
        patch = {"metadata": {"annotations": annotations}}
        if image:
            patch["spec"] = {"template": {"spec": {"containers": [{"name": "app", "image": image}]}}}
        if replicas is not None:
            patch.setdefault("spec", {})["replicas"] = replicas
        self.oc("patch", "deployment", self.service, "--type=strategic", "-p", json.dumps(patch))

    def trigger(self, paused):
        rules = json.loads(self.deployment()["metadata"]["annotations"][TRIGGERS])
        matching = [r for r in rules if r["from"]["name"] == self.service + ":rolling"
                    and r["fieldPath"] == 'spec.template.spec.containers[?(@.name=="app")].image']
        if len(matching) != 1:
            raise Failure("Genau ein ImageStream-Trigger für Container app erforderlich")
        matching[0]["paused"] = paused
        return json.dumps(rules, separators=(",", ":"))

    def hold(self, bad, healthy):
        # One API write pauses the trigger and pins the last known healthy image.
        annotations = {TRIGGERS: self.trigger(True), PENDING: bad}
        if healthy:
            self.patch(annotations, self.registry.ref(healthy))
        else:
            annotations[PARKED] = str(self.deployment()["spec"].get("replicas", 1))
            self.patch(annotations, replicas=0)

    def import_digest(self, expected):
        self.oc("import-image", self.service + ":rolling", "--confirm", "--scheduled=true")
        def imported():
            stream = json.loads(self.oc("get", "imagestream", self.service, "-o", "json"))
            return any(t["tag"] == "rolling" and t.get("items") and t["items"][0]["image"] == expected
                       for t in stream.get("status", {}).get("tags", []))
        self.wait(imported, "ImageStream-Import", expected)

    def wait(self, check, stage, expected):
        deadline = time.monotonic() + self.timeout
        while True:
            if check():
                return
            if time.monotonic() >= deadline:
                raise RolloutFailure(f"{self.service}: {stage} für {expected} nach {self.timeout}s ausstehend")
            time.sleep(4)

    def activate(self, expected):
        self.import_digest(expected)
        parked = self.deployment()["metadata"].get("annotations", {}).get(PARKED)
        self.patch({TRIGGERS: self.trigger(False), PARKED: None},
                   image=self.registry.ref(expected) if parked is not None else None,
                   replicas=int(parked) if parked is not None else None)
        self.wait_ready(expected)

    def wait_ready(self, expected):
        self.wait(lambda: ready(self.deployment(), self.pods(), self.registry, expected),
                  "Deployment und Ready-Pod mit passender imageID", expected)

    def record(self, healthy):
        self.patch({HEALTHY: healthy, PENDING: None})
