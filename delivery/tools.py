"""Small CLI boundaries shared by the publisher and the acceptance tests."""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from functools import cache
from pathlib import Path


class Failure(RuntimeError):
    pass


class CommandError(Failure):
    def __init__(self, tool, detail):
        self.detail = detail.strip()
        super().__init__(f"{tool}: {self.detail[-1800:]}")


def run(*args, cwd=None, stdin=None, env=None):
    result = subprocess.run(args, cwd=cwd, input=stdin, capture_output=True,
                            encoding="utf-8", errors="replace", env=env)
    if result.returncode:
        raise CommandError(args[0], result.stderr or result.stdout)
    return result.stdout.strip()


def retry(operation, *, attempts=3, sleep=time.sleep):
    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except (CommandError, OSError) as exc:
            if attempt == attempts:
                raise
            print(f"Versuch {attempt}/{attempts}: {exc}", file=sys.stderr, flush=True)
            sleep(2 ** attempt)


def digest(value):
    if not isinstance(value, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", value):
        raise Failure(f"Ungültiger Manifest-Digest: {value!r}")
    return value


class Registry:
    def __init__(self, image):
        self.image = image

    def ref(self, value):
        return f"{self.image}@{digest(value)}"

    def lookup(self, tag):
        def lookup():
            try:
                return digest(run("regctl", "image", "digest", f"{self.image}:{tag}"))
            except CommandError as exc:
                if re.search(r"\b(404|manifest unknown|name unknown|manifest_unknown|name_unknown)\b",
                             exc.detail, re.I):
                    return None
                raise
        return retry(lookup)

    def tag(self, value, tag):
        target = f"{self.image}:{tag}"
        retry(lambda: run("regctl", "image", "copy", self.ref(value), target))
        if self.lookup(tag) != value:
            raise Failure(f"Digest nach dem Setzen von {target} abweichend")

    @cache
    def config_digest(self, value):
        raw = retry(lambda: run("regctl", "manifest", "get", self.ref(value), "--format", "raw-body"))
        return digest(json.loads(raw)["config"]["digest"])

    def check_release(self, value, release):
        config = self.config_digest(value)
        obj = json.loads(retry(lambda: run("regctl", "blob", "get", self.image, config)))
        labels = obj.get("config", {}).get("Labels") or {}
        if (obj.get("os"), obj.get("architecture")) != ("linux", "amd64") or any(
            labels.get(key) != expected for key, expected in release.labels().items()
        ):
            raise Failure(f"Kandidat {value} passt nicht zu Plattform und Release {release.tag}")

    def require_public(self, value):
        # A new GHCR package starts private. Check with an empty credential
        # store before promotion, so initial provisioning cannot quarantine it.
        with tempfile.TemporaryDirectory() as work:
            Path(work, "config.json").write_text('{"auths":{}}')
            env = dict(os.environ, DOCKER_CONFIG=work, REGCTL_CONFIG=str(Path(work, "regctl.json")))
            try:
                retry(lambda: run("regctl", "manifest", "get", self.ref(value), "--format", "raw-body", env=env))
            except CommandError as exc:
                raise Failure(f"Anonymer Pull von {self.ref(value)} fehlgeschlagen. "
                              "GHCR-Paketsichtbarkeit Public und Registry-Erreichbarkeit prüfen.") from exc
