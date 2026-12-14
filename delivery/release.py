"""Select the maintained, published source independently of deployment status."""

import json
import re
from pathlib import Path

from .tools import CommandError, Failure, retry, run


def maintained(repo, context, ref="HEAD"):
    return run("git", "log", "-1", "--first-parent", "--format=%H", ref, "--", context, cwd=repo)


def validate_bases(dockerfile):
    stages = set()
    external = 0
    for line in dockerfile.read_text(encoding="utf-8").splitlines():
        if not re.match(r"^\s*FROM\s", line, re.I):
            continue
        match = re.fullmatch(r"\s*FROM\s+(?:--platform=\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?\s*",
                             line, re.I)
        if not match:
            raise Failure(f"Ungültige FROM-Zeile: {line}")
        base, alias = match.groups()
        if base.lower() not in stages and base != "scratch":
            if not re.fullmatch(r"[^@\s]+:[\w.\-]+@sha256:[0-9a-f]{64}", base):
                raise Failure(f"Externe Basis braucht tag@sha256: {base}")
            external += 1
        if alias:
            stages.add(alias.lower())
    if not external:
        raise Failure("Keine gepinnte externe Basis gefunden")


class Release:
    def __init__(self, repo, context, service, branch, github_repo):
        self.repo = Path(repo).resolve()
        self.context = context
        self.service = service
        self.branch = branch
        self.github_repo = github_repo
        self.created = False
        if not (self.repo / context).resolve().is_relative_to(self.repo):
            raise Failure("Build-Kontext liegt außerhalb des Consumer-Repositories")
        self.sha = maintained(self.repo, context)
        if not re.fullmatch(r"[a-f0-9]{40}", self.sha):
            raise Failure("Kein Release-Commit für den Build-Kontext gefunden")
        self.tag = f"{service}-{self.sha}"

    def metadata(self):
        try:
            data = run("gh", "api", f"repos/{self.github_repo}/releases/tags/{self.tag}")
        except CommandError as exc:
            if "(HTTP 404)" in exc.detail:
                return None
            raise
        obj = json.loads(data)
        if obj["draft"] or obj["prerelease"] or not obj["published_at"] or obj["tag_name"] != self.tag:
            raise Failure(f"{self.tag} ist kein veröffentlichtes stabiles Release")
        return obj

    def labels(self):
        return {"org.opencontainers.image.source": f"https://github.com/{self.github_repo}",
                "org.opencontainers.image.revision": self.sha, "org.opencontainers.image.version": self.tag}

    def verify_tag(self):
        if not retry(self.metadata):
            raise Failure(f"Release {self.tag} fehlt")
        ref = f"refs/tags/{self.tag}"
        retry(lambda: run("git", "fetch", "--no-tags", "origin", ref, cwd=self.repo))
        if run("git", "rev-parse", "FETCH_HEAD^{commit}", cwd=self.repo) != self.sha:
            raise Failure(f"Tag {self.tag} zeigt auf den falschen Commit")

    def create(self):
        run("gh", "release", "create", self.tag, "--repo", self.github_repo,
            "--target", self.sha, "--latest=false", "--title", self.tag,
            "--notes", f"Geprüfter Quellstand für {self.service}: {self.sha}. Image-Freigabe im Actions-Lauf.")

    def checkout(self, directory):
        if not retry(self.metadata):
            self.create()
            self.created = True
        self.verify_tag()
        run("git", "worktree", "add", "--detach", str(directory), "FETCH_HEAD", cwd=self.repo)
        root = (directory / self.context).resolve()
        if not root.is_relative_to(directory.resolve()):
            raise Failure("Ungültiger Build-Kontext im Release")
        validate_bases(root / "Dockerfile")
        return root

    def current(self):
        self.verify_tag()
        retry(lambda: run("git", "fetch", "--no-tags", "origin", f"refs/heads/{self.branch}", cwd=self.repo))
        return maintained(self.repo, self.context, "FETCH_HEAD") == self.sha


def candidate(registry, revision, build, *, new_release=False):
    tag = f"candidate-{revision}"
    try:
        value = registry.lookup(tag)
    except CommandError as exc:
        # GHCR can deny a pull before the very first push creates the package.
        # Only the job that just created this release may bootstrap on denial.
        if not new_release or not re.search(r"\b(401|403|unauthorized|denied)\b", exc.detail, re.I):
            raise
        value = None
    if value:
        return value, False
    # A lost push acknowledgement can be recovered from the candidate tag.
    try:
        build(f"{registry.image}:{tag}")
    except CommandError:
        if not registry.lookup(tag):
            raise
    value = registry.lookup(tag)
    if not value:
        raise Failure(f"Kandidat {tag} nach Build nicht in der Registry")
    return value, True


def build_image(root, target, release):
    labels = [arg for key, value in release.labels().items() for arg in ("--label", f"{key}={value}")]
    run("docker", "buildx", "build", "--platform", "linux/amd64", "--provenance=false",
        "--sbom=false", "--load", "--tag", target, *labels, str(root))
    retry(lambda: run("docker", "push", target))
